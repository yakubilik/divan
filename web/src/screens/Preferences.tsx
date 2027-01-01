/** Settings: three sections — General, Computers, Accounts (settings redesign,
 *  8 Dec 2026).
 *
 *  General is what a new chat opens with beside what is this browser's (theme,
 *  language, dictation). Computers is one card a computer: the one the panel
 *  manages carries its default folder, how long a quiet chat waits before it is
 *  archived, the folders an agent may open, the tools installed on it and the
 *  devices paired with it, over one mono line of what it is; every card has its
 *  Screen and Use this machine. Accounts is the sign-ins by tool, with the pool
 *  and moving a sign-in under `more`, and what is left of the plan beside the
 *  title. The seven sections this page had before (Computers, Accounts, New
 *  chat defaults, Tools, Appearance, Security, About) fold into these, and
 *  their ids still open the one that holds them (`sectionOf`).
 *
 *  TODO(daemon): the reference draws "Faster at home" (a direct Wi-Fi link) on
 *  a computer's card; the protocol has no such setting, so it is left off
 *  rather than faked.
 */
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import { SIZE, T, toneColours, useTheme, type Tone } from '../lib/theme';
import { Icon, P, Spinner, mono } from '../ui/kit';
import {
  Button, Card, Cell, Choice, Note, Quoted, Row, SectionHeader, Select, SidePanel,
  StatusDot, Tag, Well, Write, type PanelItem,
} from '../ui/divan';
import { Modal, ModalHead } from '../components/Modal';
import { HandoverView } from '../components/Handover';
import { PhonePairDialog } from '../components/PhonePair';
import { ProviderMark } from '../components/Sidebar';
import { Pool } from './Pool';
import { hostAddr, hostName, onAnyEvent, useFleet, type HostSlot } from '../lib/fleet';
import { defaultAgent, hostDefaults, newChatCwd, providerDefaults, resolveDefaults, usePrefs } from '../lib/prefs';
import { installTool, listAgents, pairComputer, parsePairing, setDefaultCwd, toolStatus } from '../lib/actions';
import { modelEfforts, modelRows } from '../lib/model-settings';
import {
  availability, cloudSpeechAllowed, setCloudSpeechAllowed, dictateEngine, dictateLang, install, langChoices, langName,
  setDictateEngine, setDictateLang, support, type Availability, type EnginePref,
} from '../lib/dictate';
import { errText, LANG_LABEL, LANG_PREFS, langPref, setLangPref, t } from '../lib/i18n';
import { talkLang } from '../lib/talk';
import { useLang } from '../lib/use-lang';
import { ago, tilde, until, uptime } from '../lib/format';
import { copyText } from '../lib/clipboard';
import {
  PROVIDERS, TOOL_NAMES,
  type Agent, type CliAccount, type HostConfig, type LoginMethod, type LoginPrompt, type Provider, type ShareResult,
  type ToolStatus,
} from '../lib/protocol';
import { refusalText } from '../lib/refusal';
import { signInState, signInWords } from '../lib/machine';
import { START, inFlight, looksLikeEmailCode, sameSignIn, step } from '../lib/signin';
import { left as leftWords, sharedWith } from '../lib/account-display';

/** The daemon labels the machine's own account in English ("This computer's
 *  account") because it has no idea who is asking. i18n already carries the
 *  phrase, so the panel says it in its own language. */
function accountName(a: { is_default: boolean; label: string }): string {
  return a.is_default ? t('useDefaultAccount') : a.label;
}

export type SectionId = 'general' | 'computers' | 'accounts' | 'computer';

const SECTIONS: { id: SectionId; label: string }[] = [
  { id: 'general', get label() { return t('prefsGeneral'); } },
  { id: 'computers', get label() { return t('shellComputers'); } },
  { id: 'accounts', get label() { return t('accounts'); } },
];

/** Where each of the seven old sections went: a kept link to one of them opens
 *  the section that holds its content now. */
const FOLDED: Record<string, SectionId> = {
  defaults: 'general', appearance: 'general',
  hosts: 'computers', tools: 'computers', security: 'computers', about: 'computers',
};

/** The section an address names, old ids included; General where it names none. */
export function sectionOf(id?: string | null): SectionId {
  if (id === 'general' || id === 'computers' || id === 'accounts') return id;
  return FOLDED[id ?? ''] ?? 'general';
}

/** The daemon's own words for a sign-in route. Which of these are on offer is
 *  the computer's answer (tool.status), not a guess made here. */
const METHOD: Record<string, { label: string; body: string }> = {
  token: { get label() { return t('mToken'); }, get body() { return t('mTokenBody'); } },
  subscription: { get label() { return t('mSubscription'); }, get body() { return t('preferenSignInOnA'); } },
  console: { get label() { return t('mConsole'); }, get body() { return t('preferenPayAsYouGo'); } },
  sso: { get label() { return t('mSso'); }, get body() { return t('mSsoBody'); } },
  api_key: { get label() { return t('mApiKey'); }, get body() { return t('preferenPasteTheKeyNo'); } },
  device: { get label() { return t('mDevice'); }, get body() { return t('mDeviceBodyPanel'); } },
  google: { get label() { return t('mGoogle'); }, get body() { return t('mGoogleBody'); } },
  browser_here: { get label() { return t('preferenThatComputerSBrowser'); }, get body() { return t('preferenCompletesOnItsOwn'); } },
};

function methodName(id: string): string { return METHOD[id]?.label ?? id; }

function err(e: any): string { return errText(e?.code, e?.message); }

function hostDetail(slot: HostSlot): string {
  if (slot.status === 'online') return t('wordOnline');
  if (slot.status === 'connecting') return `${t('connecting')}…`;
  if (slot.status === 'unauthorized') return refusalText(slot.refusal).short;
  return slot.lastOnline ? `${t('offline')} · ${ago(slot.lastOnline / 1000)}` : t('offline');
}

/* ── small pieces ─────────────────────────────────────────────────────── */

/** A destructive step never happens on the click that asked for it. The shell
 *  is the panel's own dialog; what is inside it is the design system's. */
function Confirm({ title, body, action, onConfirm, onClose }: {
  title: string; body: string; action: string; onConfirm: () => void; onClose: () => void;
}) {
  return (
    <Modal onClose={onClose} width={440}>
      <ModalHead title={title} onClose={onClose} />
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: '16px 20px 18px' }}>
        <div style={{ fontSize: 13.5, lineHeight: 1.5, color: T.ink2 }}>{body}</div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <Button face="outline" label={t('cancel')} onClick={onClose} />
          <Button label={action} onClick={() => { onConfirm(); onClose(); }} />
        </div>
      </div>
    </Modal>
  );
}

/** A sentence about the whole of a section rather than about one card. The
 *  quiet one is a card of `ink2`; the one that wants reading twice is the
 *  design's own washed note. */
function Aside({ children, tone = 'mute' }: {
  children: React.ReactNode; tone?: 'mute' | 'warn';
}) {
  if (tone === 'warn') return <Note tone="amber" icon={P.warn} title={children} />;
  return (
    <Card>
      <div style={{ fontSize: 13.5, lineHeight: 1.5, color: T.ink2 }}>{children}</div>
    </Card>
  );
}

/** The mono heading over a group of rows: Web15 W18's own, and `SectionHeader`
 *  already draws it. */
function Mark({ children }: { children: React.ReactNode }) {
  return <SectionHeader kind="mark" title={children} />;
}

/** A value being typed: the card's own inset block with nothing but a field in
 *  it, which is what Web14 W9 writes a ticket into. */
function Field({ value, onChange, placeholder, secret, autoFocus, onEnter, lines }: {
  value: string; onChange: (v: string) => void; placeholder?: string;
  secret?: boolean; autoFocus?: boolean; onEnter?: () => void; lines?: number;
}) {
  return (
    <Quoted>
      <Write
        value={value} onChange={onChange} placeholder={placeholder}
        secret={secret} autoFocus={autoFocus} lines={lines} label={placeholder}
        onKeyDown={(e) => { if (e.key === 'Enter' && onEnter && !lines) { e.preventDefault(); onEnter(); } }}
      />
    </Quoted>
  );
}

/** One of a set of answers, as a row rather than as a dot: the chosen one is
 *  the row filled with `s2`, which is how Web15 draws the one you are on. */
function Pick({ label, hint, right, on, first, onPick }: {
  label: string; hint?: string; right?: string; on: boolean; first?: boolean; onPick: () => void;
}) {
  return (
    <Row
      first={first} title={label} note={hint} meta={right ?? null}
      tone={on ? 'ink2' : undefined} wash={on}
      right={on ? <Icon path={P.check} size={16} color={T.ink} /> : undefined}
      onClick={onPick}
      style={{ padding: '11px 18px' }}
    />
  );
}

/** Something a row can do that is not what the row is for: a word, not a
 *  button, so the one filled button beside it is the one that reads. */
function Quiet({ label, onClick, disabled }: { label: string; onClick: () => void; disabled?: boolean }) {
  return (
    <button type="button" className="dv-hit" onClick={onClick} disabled={disabled} style={{
      background: 'transparent', border: 'none', padding: '4px 0', font: 'inherit',
      fontSize: 13, fontWeight: 500, color: disabled ? T.ink3 : T.ink2, cursor: disabled ? 'default' : 'pointer',
      whiteSpace: 'nowrap',
    }}>{label}</button>
  );
}

/* ── login ────────────────────────────────────────────────────────────── */

/** The way a tool signs in when the computer has not yet said which it offers:
 *  the one it would pick itself. */
const FIRST_METHOD: Record<Provider, LoginMethod> = {
  claude: { id: 'token', needs_code: true },
  codex: { id: 'device', needs_code: false },
  gemini: { id: 'google', needs_code: true },
};

/** A numbered step of the sheet: what to do, said once, over the thing that
 *  does it. */
function StepHead({ n, children }: { n?: number; children: React.ReactNode }) {
  return (
    <div style={{ display: 'flex', alignItems: 'baseline', gap: 9, fontSize: 14, fontWeight: 600 }}>
      {n != null && <span style={{ ...mono, fontSize: 12, color: T.ink3 }}>{n}</span>}
      <span>{children}</span>
    </div>
  );
}

/** The middle of the sheet while there is nothing for a person to do but wait:
 *  one moving thing, and the sentence saying what it is waiting for. */
function Waiting({ children, note }: { children: React.ReactNode; note?: React.ReactNode }) {
  return (
    <div style={{
      display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10,
      padding: '26px 0 22px', textAlign: 'center',
    }}>
      <Spinner size={22} color={T.ink2} />
      <div style={{ fontSize: 15, fontWeight: 600 }}>{children}</div>
      {!!note && <div style={{ fontSize: 13, lineHeight: 1.45, color: T.ink2, maxWidth: 360 }}>{note}</div>}
    </div>
  );
}

/** Signing one account in, from choosing how to the computer saying yes.
 *
 *  One thing on the sheet at a time, and the sheet changes when the sign-in
 *  does: how to sign in, then the page to open and the code it gives back, then
 *  a spinner while the computer finishes, then `Signed in` — which closes on
 *  its own, because there is nothing left to press. Where it stands is decided
 *  in `lib/signin.ts`.
 *
 *  It used to keep the link on screen after the code had been sent, with
 *  nothing saying the code was being checked; and a sign-in the computer
 *  settled inside the request (a key) left it on "Preparing the sign-in page…"
 *  for good (26 Nov 2026). */
export function LoginSheet({ hostKey, account, methods, auto, taken = [], onClose, onFinished }: {
  hostKey: string;
  account: CliAccount;
  methods: LoginMethod[];
  /** The other sign-ins of this tool on that computer: a new one that comes
   *  back as one of them is said to be a copy rather than a success. */
  taken?: { detail: string; name: string }[];
  /** Opened by adding the account: the sign-in starts by itself on the usual
   *  way, with no first step to press through. */
  auto?: boolean;
  onClose: () => void;
  onFinished: () => void;
}) {
  const call = useFleet((s) => s.call);
  const lastOnline = useFleet((s) => s.hosts[hostKey]?.lastOnline ?? null);
  // Before the computer has said which ways it offers, the one it would pick
  // itself.
  const options = methods.length ? methods : [FIRST_METHOD[account.provider] ?? { id: 'token', needs_code: true }];
  const [method, setMethod] = useState<LoginMethod>(options[0]);
  const picked = useRef(false);
  // The first way is the one nearly everybody wants; the rest are a press away
  // rather than a list to read before starting.
  const [others, setOthers] = useState(false);
  const [state, go] = useReducer(step, START);
  // A sign-in being renewed already knows its address.
  const [email, setEmail] = useState(account.detail?.match(/[^\s@]+@[^\s@]+\.[^\s@]+/)?.[0] ?? '');
  const [apiKey, setApiKey] = useState('');
  const [code, setCode] = useState('');
  const [opened, setOpened] = useState(false);
  const [copied, setCopied] = useState<'link' | 'code' | null>(null);
  const { stage, prompt } = state;
  const stateRef = useRef(state);
  stateRef.current = state;
  const finishedRef = useRef(false);
  const finishOnce = useCallback(() => {
    if (finishedRef.current) return;
    finishedRef.current = true;
    onFinished();
  }, [onFinished]);

  useEffect(() => {
    if (!methods.length) return;
    setMethod((cur) => {
      const exact = methods.find((m) => m.id === cur.id);
      if (picked.current && exact) return exact;
      if (stage === 'method') return methods[0];
      return exact ?? cur;
    });
  }, [methods, stage]);

  // A Claude subscription is signed in by the computer's own browser: the
  // address is all it needs to have Claude e-mail a code, and the code is all
  // that comes back from here (daemon mail_signin.py).
  const mailed = account.provider === 'claude' && method.id === 'subscription';
  const mailCode = !!prompt?.mail;

  // The daemon sends login events only to the device that asked for the login,
  // which is this computer's one client — so the fleet tap is enough.
  useEffect(() => {
    return onAnyEvent((k, ev) => {
      if (k !== hostKey) return;
      const d: any = ev.data || {};
      if (d.account_id !== account.id) return;
      if (ev.event === 'account.login.prompt') go({ type: 'prompt', prompt: d as LoginPrompt });
      if (ev.event === 'account.login.done') {
        go({ type: 'done', ok: !!d.ok, detail: d.detail, why: d.ok ? null : errText(d.error_code, d.error) });
        if (d.ok) finishOnce();
      }
    });
  }, [hostKey, account.id, finishOnce]);

  const seenOnline = useRef(lastOnline);
  useEffect(() => {
    if (!lastOnline || lastOnline === seenOnline.current) {
      seenOnline.current = lastOnline;
      return;
    }
    seenOnline.current = lastOnline;
    if (!inFlight(stateRef.current)) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    call<{ accounts?: CliAccount[] }>(hostKey, 'account.list', {})
      .then((r) => {
        if (!alive || stateRef.current.stage === 'done') return;
        const found = (r?.accounts ?? []).find((a) => a.id === account.id);
        const completed = !!found?.logged_in && (
          !account.logged_in
          || found.detail !== account.detail
          || found.expires_at !== account.expires_at
        );
        if (completed && found) {
          go({ type: 'done', ok: true, detail: found.detail });
          finishOnce();
          return;
        }
        timer = setTimeout(() => {
          if (!alive) return;
          const cur = stateRef.current;
          if (cur.stage === 'finishing') {
            go(method.needs_key
              ? { type: 'refused', why: t('chatPaneThatDidNotReach') }
              : { type: 'unsent', why: t('chatPaneThatDidNotReach') });
          } else if ((cur.stage === 'waiting' || cur.stage === 'code') && !cur.prompt) {
            go({ type: 'refused', why: t('chatPaneThatDidNotReach') });
          }
        }, 350);
      })
      .catch(() => {});
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, [lastOnline, hostKey, account.id, account.logged_in, account.detail, account.expires_at, method.needs_key, call, finishOnce]);

  const cancel = useCallback(() => {
    call(hostKey, 'account.login.cancel', { account_id: account.id }).catch(() => {});
  }, [hostKey, account.id]);

  // Leaving the sheet with a pty still open would strand it for 15 minutes.
  useEffect(() => () => { cancel(); }, [cancel]);

  // A success needs a beat to be read, then gets out of the way on its own.
  const close = useRef(onClose);
  close.current = onClose;
  const signedIn = stage === 'done' && state.ok;
  // The browser was already signed in as somebody this computer has.
  const twin = signedIn ? sameSignIn(state.detail, taken) : null;
  useEffect(() => {
    // A copy of another account is not left to close by itself: it has to be read.
    if (!signedIn || twin) return undefined;
    const t = setTimeout(() => close.current(), 1600);
    return () => clearTimeout(t);
  }, [signedIn, !!twin]);

  const start = async () => {
    setCode(''); setOpened(false);
    go({ type: 'start', key: !!method.needs_key });
    try {
      const r: any = await call(hostKey, 'account.login', {
        account_id: account.id,
        method: method.id,
        ...(method.wants_email && email.trim() ? { email: email.trim() } : {}),
        ...(method.needs_key ? { api_key: apiKey } : {}),
      });
      go({ type: 'started', needsCode: !!r?.needs_code });
    } catch (e) {
      go({ type: 'refused', why: err(e) });
    }
  };

  // Add was the decision; there is nothing left to ask before the page. A key
  // is the one way that cannot start by itself — it has to be pasted first.
  // On a timer so that a mount React undoes at once (its strict mode) starts
  // nothing, rather than starting a sign-in and cancelling it.
  useEffect(() => {
    if (!auto || options[0].needs_key || (mailed && !email.trim())) return undefined;
    const t = setTimeout(() => { void start(); }, 0);
    return () => clearTimeout(t);
  }, []);

  /** Back to choosing how, from a sign-in already under way: the one on that
   *  computer is called off, and the list of ways is open. */
  const another = () => {
    cancel();
    setCode('');
    setOthers(true);
    go({ type: 'again' });
  };

  const submit = async () => {
    if (stage !== 'code' || code.trim().length < (mailCode ? 4 : 10)) return;
    go({ type: 'submit' });
    try {
      await call(hostKey, 'account.login.submit', { account_id: account.id, code: code.trim() });
    } catch (e) {
      go({ type: 'unsent', why: err(e) });
    }
  };

  const open = () => {
    if (!prompt?.url) return;
    setOpened(true);
    window.open(prompt.url, '_blank', 'noopener');
  };
  const copy = (what: 'link' | 'code', text: string) => {
    void copyText(text);
    setCopied(what);
    setTimeout(() => setCopied((was) => (was === what ? null : was)), 1600);
  };
  const canStart = (!method.needs_key || !!apiKey.trim()) && (!mailed || email.includes('@'));
  const openButton = !!prompt?.url && (
    <span style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
      <Button face={opened ? 'outline' : 'ink'} icon={P.external} label={t('loginOpen')} onClick={open} />
      <Button face="outline" icon={P.copy} label={copied === 'link' ? t('copied') : t('preferenCopyLink')}
        onClick={() => copy('link', prompt.url!)} />
    </span>
  );

  return (
    <Modal onClose={onClose} width={520} pinned={inFlight(state)}>
      <ModalHead
        title={t('preferenSignInTo', { v1: TOOL_NAMES[account.provider] ?? account.provider })}
        subtitle={accountName(account)}
        onClose={onClose}
      />
      <div style={{
        padding: 20, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 16,
      }}>
        {stage === 'method' && (
          <>
            {others ? (
              <Card inset={false}>
                {options.map((m, i) => (
                  <Pick
                    key={m.id} first={i === 0}
                    label={methodName(m.id)} hint={METHOD[m.id]?.body ?? ''}
                    on={m.id === method.id} onPick={() => { picked.current = true; setMethod(m); }}
                  />
                ))}
              </Card>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <div style={{ fontSize: 15, fontWeight: 600 }}>{methodName(method.id)}</div>
                {!!METHOD[method.id]?.body && (
                  <div style={{ fontSize: 13.5, lineHeight: 1.45, color: T.ink2 }}>{METHOD[method.id].body}</div>
                )}
              </div>
            )}

            {method.wants_email && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                <Field value={email} onChange={setEmail} autoFocus placeholder={t('loginEmail')} onEnter={start} />
                <div style={{ fontSize: 12.5, color: T.ink3, lineHeight: 1.45 }}>
                  {mailed
                    ? t('preferenClaudeEmailsACode')
                    : t('preferenTheAccountSEmail')}
                </div>
              </div>
            )}

            {method.needs_key && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                <Field value={apiKey} onChange={setApiKey} secret autoFocus placeholder={t('keyPlaceholder')}
                  onEnter={() => { if (canStart) void start(); }} />
                <div style={{ fontSize: 12.5, color: T.ink3, lineHeight: 1.45 }}>
                  {t('preferenKeptOnThatComputer')}
                  {account.provider === 'claude' ? t('preferenATokenFromClaude') : ''}
                </div>
              </div>
            )}

            {!others && options.length > 1 && (
              <button type="button" className="dv-hit" onClick={() => setOthers(true)} style={{
                alignSelf: 'flex-start', background: 'transparent', border: 'none', padding: 0,
                font: 'inherit', fontSize: 13, color: T.ink2, textDecoration: 'underline', cursor: 'pointer',
              }}>{t('preferenSignInAnotherWay')}</button>
            )}
          </>
        )}

        {stage === 'waiting' && !prompt && (
          <Waiting>
            {method.here ? t('preferenOpeningTheBrowserOn') : t('preferenPreparingTheSignIn')}
          </Waiting>
        )}

        {/* Nothing to paste back: a one-time code typed into the page, or a
            sign-in that completes on its own once the page is approved. */}
        {stage === 'waiting' && !!prompt && (
          <>
            {!!prompt.code && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
                <StepHead n={1}>{t('preferenCopyThisCode')}</StepHead>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <Quoted style={{ flex: 1, fontSize: 20, letterSpacing: 3, color: T.ink }}>{prompt.code}</Quoted>
                  <Button face="outline" icon={P.copy} label={copied === 'code' ? t('copied') : t('copy')}
                    onClick={() => copy('code', prompt.code!)} />
                </div>
              </div>
            )}
            {!!prompt.url && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
                <StepHead n={prompt.code ? 2 : undefined}>
                  {prompt.verify ? t('preferenVerifyTheAccount')
                    : prompt.code ? t('preferenOpenThePageAnd') : t('preferenApproveTheSignIn')}
                </StepHead>
                {openButton}
              </div>
            )}
            <div style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: 13.5, color: T.ink2 }}>
              <Spinner size={14} color={T.ink3} />{' '}{t('preferenWaitingForYouTo')}
            </div>
          </>
        )}

        {stage === 'code' && !prompt && mailed && !!email.trim() && (
          <Waiting>{t('preferenAskingClaudeToEmail', { v1: email.trim() })}</Waiting>
        )}

        {stage === 'code' && mailCode && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
            <StepHead>{t('preferenPasteTheCodeClaude')}{' '}{prompt?.email || email.trim()}</StepHead>
            <Field value={code} onChange={setCode} autoFocus onEnter={submit}
              placeholder={t('preferen123456OrTheLink')} />
          </div>
        )}

        {/* The check claude.ai put up in this computer's browser: the page
            itself, solved here as an agent's handover is (and on the phone). */}
        {!!prompt?.captcha_id && inFlight(state) && (
          <Note tone="amber" icon={P.warn} title={t('preferenClaudeWantsACheck')}
            body={<>
              {t('preferenSolveItHere')}
              <div style={{ marginTop: 10 }}>
                <HandoverView key={prompt.captcha_id} hostKey={hostKey} id={prompt.captcha_id} rpc="captcha" reason="captcha" />
              </div>
            </>} />
        )}

        {stage === 'code' && !mailCode && !(mailed && !prompt && !!email.trim()) && (
          <>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
              <StepHead n={1}>{t('preferenOpenTheSignIn')}</StepHead>
              {prompt?.url ? openButton : (
                <div style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: 13.5, color: T.ink2 }}>
                  <Spinner size={14} color={T.ink3} />{' '}{t('preferenPreparingTheSignIn')}
                </div>
              )}
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 9 }}>
              <StepHead n={2}>{t('preferenPasteTheCodeThe')}</StepHead>
              <Field value={code} onChange={setCode} autoFocus onEnter={submit}
                placeholder={t('preferenTheCodeFromThe')} />
              {looksLikeEmailCode(code) && (
                <div style={{ fontSize: 12.5, lineHeight: 1.45, color: T.amber }}>
                  {t('preferenThatLooksLikeThe')}
                </div>
              )}
            </div>
            {!!prompt?.expires_at && (
              <Cell text={t('preferenThisLinkWorksFor', { until: until(prompt.expires_at) })} tone="ink3" />
            )}
          </>
        )}

        {stage === 'finishing' && (
          <Waiting note={t('preferenAFewSecondsThis')}>
            {method.needs_key ? t('preferenCheckingTheKey') : t('preferenSigningIn')}
          </Waiting>
        )}

        {stage === 'done' && state.ok && (
          <div style={{
            display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 8,
            padding: '26px 0 22px', textAlign: 'center',
          }}>
            <Well icon={P.check} />
            <div style={{ fontSize: 17, fontWeight: 600 }}>{t('moveDone')}</div>
            {!!state.detail && <div style={{ fontSize: 13.5, color: T.ink2 }}>{state.detail}</div>}
          </div>
        )}

        {!!twin && (
          <Note tone="amber" icon={P.warn}
            title={t('preferenThisIsTheSame', { name: twin.name })}
            body={t('preferenTheBrowserWasAlready')} />
        )}

        {!!state.problem && (
          <Note tone="red" icon={P.warn}
            title={stage === 'done' ? t('loginFailed') : t('terminalThatDidNotWork')} body={state.problem} />
        )}
      </div>

      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 8,
        padding: '12px 20px', borderTop: `1px solid ${T.line}`,
      }}>
        {stage === 'method' && (
          <>
            <Button face="outline" label={t('cancel')} onClick={onClose} />
            <Button label={t('preferenStart')} onClick={start} disabled={!canStart} />
          </>
        )}
        {inFlight(state) && (
          <>
            {/* A sign-in that started by itself never showed the other ways. */}
            {stage !== 'finishing' && options.length > 1 && (
              <span style={{ marginRight: 'auto' }}><Quiet label={t('preferenSignInAnotherWay')} onClick={another} /></span>
            )}
            <Button face="outline" label={t('cancel')} onClick={onClose} />
            {stage === 'code' && (
              <Button label={t('preferenVerify')} onClick={submit} disabled={code.trim().length < (mailCode ? 4 : 10)} />
            )}
          </>
        )}
        {stage === 'done' && (
          state.ok
            ? <>
                {!!twin && <Button face="outline" label={t('preferenSignInAgain')} onClick={() => { setCode(''); go({ type: 'again' }); }} />}
                <Button label={t('loginDone')} onClick={onClose} />
              </>
            : <>
                <Button face="outline" label={t('divanClose')} onClick={onClose} />
                <Button label={t('tryAgain')} onClick={() => { setCode(''); go({ type: 'again' }); }} />
              </>
        )}
      </div>
    </Modal>
  );
}


/* ── parts of a section ───────────────────────────────────────────────── */

/** Two columns side by side, one under the other where the page is too narrow
 *  for both (`.dv-prefs-cols`). */
function Columns({ children }: { children: React.ReactNode }) {
  return <div className="dv-prefs-cols">{children}</div>;
}

function Column({ children }: { children: React.ReactNode }) {
  return <div className="dv-prefs-col">{children}</div>;
}

/** A run of settings under one quiet label, in one card, with a sentence under
 *  it where the group needs one (the reference's `glabel` and `box`). */
function Group({ label, foot, children }: {
  label: React.ReactNode; foot?: React.ReactNode; children: React.ReactNode;
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0 }}>
      <Mark>{label}</Mark>
      <Card inset={false} style={{ padding: '2px 0' }}>{children}</Card>
      {!!foot && <div style={{ fontSize: 12.5, lineHeight: 1.5, color: T.ink3, padding: '0 2px' }}>{foot}</div>}
    </div>
  );
}

/** A page's own title, with whatever stands at the far end of it. */
function PageHead({ title, right }: { title: string; right?: React.ReactNode }) {
  return (
    <SectionHeader kind="page" title={title}>
      {!!right && (
        <span style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>{right}</span>
      )}
    </SectionHeader>
  );
}

/* ── General ──────────────────────────────────────────────────────────── */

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

/** One setting: its name, and its answer at the end of the row — a `Choice`, a
 *  `Select`, or a mono word where the answer is not the panel's to change. The
 *  layout is the stylesheet's (`.dv-setting`), so that the answer drops under
 *  the name on a phone instead of squeezing it. */
function Setting({ title, note, first, meta, tone, children }: {
  title: string; note?: React.ReactNode; first?: boolean;
  meta?: React.ReactNode; tone?: Tone; children?: React.ReactNode;
}) {
  return (
    <div className="dv-setting" style={{ borderTop: first ? undefined : `1px solid ${T.line}` }}>
      <span className="dv-setting-what">
        <span style={{ display: 'block', fontSize: 14, fontWeight: 600 }}>{title}</span>
        {!!note && (
          <span style={{ display: 'block', fontSize: 12, lineHeight: 1.45, color: T.ink3, marginTop: 2 }}>{note}</span>
        )}
      </span>
      {!!meta && (
        <span style={{ ...mono, fontSize: 12.5, fontWeight: tone ? 500 : 400, color: tone ? toneColours(tone).fg : T.ink2 }}>
          {meta}
        </span>
      )}
      {children}
    </div>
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

function GeneralSection({ hostKey, slot }: { hostKey: string | null; slot: HostSlot | null }) {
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

/* ── Computers ────────────────────────────────────────────────────────── */

/** A computer's own address; one reached through another's gateway says so. */
function addrText(cfg: HostConfig): string {
  const a = hostAddr(cfg);
  return `${a.host}:${a.port}` + (cfg.via ? ` · ${t('throughHost', { host: cfg.host })}` : '');
}

/** The one mono line a computer is summed up in: its system, its daemon, how
 *  long it has been up and what is running on it. */
function factsLine(slot: HostSlot): string {
  const info = slot.info;
  if (slot.status !== 'online' || !info) return hostDetail(slot);
  return [
    `${info.os} ${info.os_version}`.trim(),
    t('prefsDaemon', { version: info.daemon_version }),
    t('prefsUp', { time: uptime(info.uptime_s) }),
    info.active_sessions ? t('prefsRunning', { n: info.active_sessions }) : t('prefsIdle'),
  ].join(' · ');
}

/** The choices for how long a chat may be quiet before the computer archives
 *  it, the same ones the phone offers. */
const ARCHIVE_HOURS = [0, 6, 12, 24, 48, 72, 168];

function archiveLabel(h: number): string {
  if (h <= 0) return t('prefsArchiveNever');
  if (h === 24) return t('prefsArchiveDay');
  return h % 24 === 0 ? t('prefsArchiveDays', { n: h / 24 }) : t('prefsArchiveHours', { n: h });
}

/** What the computer the panel manages keeps: where a new chat opens, when a
 *  quiet chat is archived, the folders an agent may open, the tools on it (and
 *  the one button that installs a missing one), and the devices paired. */
function ComputerDetail({ hostKey, slot, tools, npm, onTools }: {
  hostKey: string; slot: HostSlot; tools: ToolStatus[]; npm: boolean | null; onTools: () => void;
}) {
  const call = useFleet((s) => s.call);
  const online = slot.status === 'online';
  const info = slot.info;
  const [problem, setProblem] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);

  // The folder is the computer's answer: what it says now, and whether somebody
  // chose it or it is simply the first root.
  const folder = newChatCwd(info);
  const chosen = !!info?.default_cwd_chosen;
  const firstRoot = info?.roots?.[0] ?? null;
  const folders = [
    { key: '', label: firstRoot ? t('preferenTheFirstRoot', { tilde: tilde(firstRoot) }) : t('preferenTheComputerSFirst') },
    ...slot.projects.map((pr) => ({ key: pr.path, label: tilde(pr.path) })),
  ];
  if (chosen && folder && !folders.some((f) => f.key === folder)) folders.push({ key: folder, label: tilde(folder) });

  // How long a chat may be quiet before it is archived: asked of the computer,
  // which keeps it in its config.
  const [archiveH, setArchiveH] = useState<number | null>(info?.auto_archive_h ?? null);
  useEffect(() => {
    if (!online) return undefined;
    let alive = true;
    call<{ hours: number }>(hostKey, 'chat.autoarchive', {})
      .then((r) => { if (alive && typeof r?.hours === 'number') setArchiveH(r.hours); })
      .catch(() => {});
    return () => { alive = false; };
  }, [hostKey, online, slot.lastOnline]);
  const archives = [...new Set([...ARCHIVE_HOURS, ...(archiveH == null ? [] : [archiveH])])].sort((a, b) => a - b);

  // Which tool is not on the computer: its own tool report where that has been
  // read, otherwise the versions it reports with its info. A daemon from before
  // a tool does not name it: that one cannot run there yet, and is not offered.
  const versions = info?.versions as Record<string, string | null> | undefined;
  const have = PROVIDERS.filter((p) => {
    const tool = tools.find((x) => x.provider === p);
    return tool ? !!tool.version : !!versions?.[p];
  });
  const missing = PROVIDERS.filter((p) => {
    const tool = tools.find((x) => x.provider === p);
    return tool ? !tool.version : !!versions && versions[p] === null;
  });
  const [installing, setInstalling] = useState<Provider | null>(null);
  const [phone, setPhone] = useState(false);
  const roots = info?.roots ?? [];

  return (
    <>
      <div style={{ borderTop: `1px solid ${T.line}` }}>
        <Columns>
          <Column>
            <Setting first title={t('prefsDefaultFolder')}>
              <Select
                label={t('prefsDefaultFolder')} value={chosen && folder ? folder : ''} disabled={!online} width={220}
                options={folders}
                onChange={(v) => { setProblem(null); setDefaultCwd(hostKey, v || null).catch((e) => setProblem(err(e))); }}
              />
            </Setting>
            <Setting title={t('prefsInstalled')}
              note={npm === false ? t('preferenWithoutItATool') : undefined}>
              <span style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                {have.map((p) => <Tag key={p} label={TOOL_NAMES[p] ?? p} />)}
                {missing.map((p) => (
                  <Button key={p} small face="outline"
                    label={installing === p ? t('installing') : `${t('install')} ${TOOL_NAMES[p] ?? p}`}
                    disabled={!!installing || !online}
                    onClick={() => {
                      setInstalling(p);
                      setSaid(null);
                      setProblem(null);
                      installTool(hostKey, p)
                        .then((r: any) => setSaid(r?.already ? t('preferenWasAlreadyThere', { p })
                          : t('toolInstalled', { p, version: r?.version ?? '' }).trim()))
                        .catch((e) => setProblem(err(e)))
                        .finally(() => { setInstalling(null); onTools(); });
                    }} />
                ))}
                {!have.length && !missing.length && <span style={{ fontSize: 13, color: T.ink3 }}>{t('machineNotReported')}</span>}
              </span>
            </Setting>
          </Column>
          <Column>
            <Setting first title={t('prefsArchiveIdle')} meta={archiveH == null ? t('machineNotReported') : null}>
              {archiveH != null && <Select
                label={t('prefsArchiveIdle')} value={String(archiveH)} disabled={!online} width={160}
                options={archives.map((h) => ({ key: String(h), label: archiveLabel(h) }))}
                onChange={(v) => {
                  setProblem(null);
                  call<{ hours: number }>(hostKey, 'chat.autoarchive', { hours: Number(v) })
                    .then((r) => setArchiveH(r?.hours ?? Number(v)))
                    .catch((e) => setProblem(err(e)));
                }}
              />}
            </Setting>
            <Setting title={t('prefsAgentsMayOpen')}
              meta={roots.length ? (
                <span style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 2 }}>
                  {roots.map((r) => <span key={r}>{tilde(r)}</span>)}
                </span>
              ) : t('machineNotReported')} />
            <Setting title={t('prefsPairedDevices')} meta={info ? String(info.connected_devices) : t('machineNotReported')}>
              <Button small face="outline" label={t('phonePairButton')} disabled={!online} onClick={() => setPhone(true)} />
            </Setting>
          </Column>
        </Columns>
      </div>
      {(problem || said) && (
        <div style={{ padding: '0 20px 10px', fontSize: 12.5, color: problem ? T.red : T.ink2 }}>{problem ?? said}</div>
      )}
      <div style={{ ...mono, fontSize: 12, color: T.ink3, padding: '12px 20px 16px', borderTop: `1px solid ${T.line}` }}>
        {factsLine(slot)}
      </div>
      {phone && <PhonePairDialog hostKey={hostKey} onClose={() => setPhone(false)} />}
    </>
  );
}

/** One computer's own settings card, for the focused computer under Machine ›
 *  Settings: its Screen and Folders links over `ComputerDetail`, with no
 *  multi-computer list and no pairing box. */
function ComputerSection({ hostKey, slot, tools, npm, onTools, onScreen, onFolders }: {
  hostKey: string;
  slot: HostSlot;
  tools: ToolStatus[];
  npm: boolean | null;
  onTools: () => void;
  onScreen?: (hostKey: string) => void;
  onFolders?: (hostKey: string) => void;
}) {
  const removeHost = useFleet((s) => s.removeHost);
  const [confirming, setConfirming] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [removal, setRemoval] = useState<string | null>(null);
  const name = hostName(slot);
  const online = slot.status === 'online';
  useEffect(() => { setConfirming(false); setRemoving(false); setRemoval(null); }, [hostKey]);
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0 }}>
      <Mark>{t('shellThisComputer')}</Mark>
      {removal && <div role="status" style={{ fontSize: 13, color: T.ink2 }}>{removal}</div>}
      <Card inset={false} style={{ flex: 'none' }}>
        <div data-computer={hostKey} className="dv-setting" style={{ padding: '16px 20px' }}>
          <span className="dv-setting-what" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <StatusDot state={online ? 'running' : slot.status === 'connecting' ? 'asking' : 'stuck'}
              hollow={!online} />
            <span style={{ minWidth: 0 }}>
              <span title={addrText(slot.cfg)} style={{ display: 'block', fontSize: 15, fontWeight: 600 }}>{name}</span>
            </span>
          </span>
          <span style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <Quiet label={t('remove')} disabled={removing} onClick={() => setConfirming(true)} />
            {!!onScreen && (
              <Button small face="outline" icon={P.monitor} label={t('shellScreen')} onClick={() => onScreen(hostKey)} />
            )}
            {!!onFolders && (
              <Button small face="outline" icon={P.folder} label={t('shellFolders')} onClick={() => onFolders(hostKey)} />
            )}
          </span>
        </div>
        <ComputerDetail key={hostKey} hostKey={hostKey} slot={slot} tools={tools} npm={npm} onTools={onTools} />
      </Card>
      {confirming && (
        <Confirm
          title={`${t('removeHost')}: ${name}?`}
          body={t(slot.cfg.via ? 'removeHostDirectory'
            : online ? 'removeHostOnline' : 'removeHostOffline')}
          action={t('remove')}
          onConfirm={() => {
            setRemoving(true);
            setRemoval(t('removingHost'));
            void removeHost(hostKey).then(
              (result) => setRemoval(t(result === 'revoked' ? 'removeHostRevoked' : result === 'local' ? 'removeHostLocal' : 'removeHostDirectoryDone')),
              () => setRemoval(t('removeHostFailed')),
            ).finally(() => setRemoving(false));
          }}
          onClose={() => setConfirming(false)}
        />
      )}
    </div>
  );
}

function ComputersSection({ tools, npm, onTools, onScreen }: {
  tools: ToolStatus[]; npm: boolean | null; onTools: () => void;
  /** Open that computer's screen. */
  onScreen?: (hostKey: string) => void;
}) {
  const { hosts, order, focus, setFocus, removeHost } = useFleet();
  const [text, setText] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [doomed, setDoomed] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removal, setRemoval] = useState<string | null>(null);

  const add = () => {
    const cfg = parsePairing(text);
    if (!cfg) { setProblem(t('preferenThatDoesNotLook')); return; }
    setProblem(null);
    pairComputer(text).then(() => setText(''), (e: any) => setProblem(e?.message || t('machinesThatComputerCouldNot')));
  };

  return (
    <>
      <PageHead title={t('shellComputers')} />
      {removal && <div role="status" style={{ fontSize: 13, color: T.ink2 }}>{removal}</div>}

      {order.map((k) => {
        const slot = hosts[k];
        if (!slot) return null;
        const here = k === focus;
        const name = slot.info?.name || slot.cfg.name;
        return (
          <Card key={k} inset={false} style={{ flex: 'none' }}>
            <div data-computer={k} className="dv-setting" style={{ padding: '16px 20px' }}>
              <span className="dv-setting-what" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <StatusDot state={slot.status === 'online' ? 'running' : slot.status === 'connecting' ? 'asking' : 'quiet'}
                  hollow={slot.status !== 'online'} />
                <span style={{ minWidth: 0 }}>
                  <span title={addrText(slot.cfg)} style={{ display: 'block', fontSize: 15, fontWeight: 600 }}>{name}</span>
                  {!here && (
                    <span style={{ ...mono, display: 'block', fontSize: 12, color: T.ink3, marginTop: 2 }}>{factsLine(slot)}</span>
                  )}
                </span>
              </span>
              <span style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <Quiet label={t('remove')} disabled={removing} onClick={() => setDoomed(k)} />
                {here ? <Tag label={t('prefsThisOne')} />
                  : <Button small label={t('prefsUseThisMachine')} onClick={() => setFocus(k)} />}
                <Button small face="outline" label={t('shellScreen')} onClick={() => onScreen?.(k)} />
              </span>
            </div>
            {here && <ComputerDetail hostKey={k} slot={slot} tools={tools} npm={npm} onTools={onTools} />}
          </Card>
        );
      })}

      <Group label={t('pairAddTitle')} foot={problem
        ? <span style={{ color: T.red }}>{problem}</span> : t('preferenRunDivanPairOn')}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: '14px 18px' }}>
          <Field
            value={text} lines={3}
            onChange={(v) => { setText(v); setProblem(null); }}
            placeholder={t('preferenDivanPairHostPort')}
          />
          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <Button label={t('preferenAdd')} onClick={add} disabled={!text.trim()} />
          </div>
        </div>
      </Group>

      {doomed && (
        <Confirm
          title={`${t('removeHost')}: ${hosts[doomed]?.info?.name || hosts[doomed]?.cfg.name || doomed}?`}
          body={t(hosts[doomed]?.cfg.via ? 'removeHostDirectory'
            : hosts[doomed]?.status === 'online' ? 'removeHostOnline' : 'removeHostOffline')}
          action={t('remove')}
          onConfirm={() => {
            setRemoving(true);
            setRemoval(t('removingHost'));
            void removeHost(doomed).then(
              (result) => setRemoval(t(result === 'revoked' ? 'removeHostRevoked' : result === 'local' ? 'removeHostLocal' : 'removeHostDirectoryDone')),
              () => setRemoval(t('removeHostFailed')),
            ).finally(() => setRemoving(false));
          }}
          onClose={() => setDoomed(null)}
        />
      )}
    </>
  );
}

/* ── Accounts ─────────────────────────────────────────────────────────── */

/** One sign-in: who it is and its state, then what can be done to it — one
 *  button that stands out (the one the row is waiting for) and the rest as
 *  quiet words beside it. Laid out by the stylesheet (`.dv-acct`) so that what
 *  can be done drops under the name on a phone. */
function AccountRow({ slot, account, now, first, busy, onLogin, onLogout, onRename, onDelete, onShare, onUnshare }: {
  slot: HostSlot;
  /** The moment the panel is drawn at, in seconds. */
  now: number;
  account: CliAccount;
  first?: boolean;
  /** A share or unshare of this account is under way. */
  busy?: boolean;
  onLogin: () => void;
  onLogout: () => void;
  onRename: () => void;
  onDelete: () => void;
  onShare: () => void;
  onUnshare: () => void;
}) {
  // A sign-in that is about to stop working, or has, says so on its own row
  // and offers the one thing that helps — signing in again.
  const state = signInState(account, now);
  const ending = state === 'expiring' || state === 'expired';
  const tone: Tone = state === 'expired' ? 'red' : ending ? 'amber' : account.logged_in ? 'run' : 'ink3';
  // Who else has it is said to anybody; giving it or taking it back is the
  // admin's, and only the admin's list says whom to (`accountSharing`).
  const shared = sharedWith(account.shared_with, slot.accountSharing?.people);
  const sharing = slot.accountSharing;
  // Google's refresh token survives being copied, so any Gemini sign-in can
  // go; a Claude one only as a token (the daemon says so if it is not).
  const canShare = !!sharing && (account.provider === 'claude' || account.provider === 'gemini')
    && !account.is_default && account.logged_in;
  const said = ending ? signInWords(account, now, leftWords) : account.logged_in ? t('preferenSignedIn') : t('machineSignedOut');
  return (
    <div className={ending ? 'dv-acct dv-tinted' : 'dv-acct'}
      style={{ background: ending ? toneColours(tone).bg : undefined, borderTop: first ? undefined : `1px solid ${T.line}` }}>
      <span className="dv-acct-who">
        <ProviderMark provider={account.provider} dim={!account.logged_in} />
        <span style={{ flex: 1, minWidth: 0 }}>
          <span style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, fontSize: 14, fontWeight: 600 }}>
            <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {accountName(account)}
            </span>
            {account.is_default && <Tag label={t('prefsDefault')} />}
            {account.has_key && <Tag label={t('preferenApiKey')} />}
            {!!shared && <Tag label={shared} />}
          </span>
          <span style={{
            display: 'block', fontSize: 12, color: T.ink3, marginTop: 2,
            whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          }}>
            {account.logged_in && account.detail ? `${account.detail} · ` : ''}
            <span style={{ color: toneColours(tone).fg }}>{said}</span>
          </span>
        </span>
      </span>
      <span className="dv-acct-acts">
        {canShare && <Quiet label={t('accountShare')} onClick={onShare} disabled={busy} />}
        {!!sharing && !!account.shared_with?.length && (
          <Quiet label={t('accountUnshare')} onClick={onUnshare} disabled={busy} />
        )}
        {!account.is_default && <Quiet label={t('rename')} onClick={onRename} />}
        {account.logged_in && <Quiet label={t('signOut')} onClick={onLogout} />}
        {!account.is_default && <Quiet label={t('delete')} onClick={onDelete} />}
        {ending && <Button small label={t('machineRenew')} onClick={onLogin} />}
        {!account.logged_in && <Button small label={t('signIn')} onClick={onLogin} />}
      </span>
    </div>
  );
}

/** What is left of the plan, as one line: the sign-in new chats use first,
 *  its fullest window. The bars are a page of their own (Quota). */
export function planLine(slot: HostSlot, now = Date.now() / 1000): string | null {
  const order = [...slot.accounts].sort((a, b) => Number(b.is_default) - Number(a.is_default)
    || PROVIDERS.indexOf(a.provider) - PROVIDERS.indexOf(b.provider));
  for (const a of order) {
    const w = (slot.limits[a.id] ?? [])
      .filter((x) => typeof x.utilization === 'number' && (x.resets_at == null || x.resets_at > now))
      .sort((x, y) => (y.utilization ?? 0) - (x.utilization ?? 0))[0];
    if (!w) continue;
    const used = Math.max(0, Math.min(1, w.utilization ?? 0));
    const left = t('prefsPlanLeft', { tool: TOOL_NAMES[a.provider] ?? a.provider, left: `${Math.round((1 - used) * 100)}%` });
    return w.resets_at ? `${left} · ${t('prefsResetsIn', { until: until(w.resets_at) })}` : left;
  }
  return null;
}

function AccountsSection({ hostKey, slot, tools, now = Date.now() / 1000 }: {
  hostKey: string; slot: HostSlot; tools: ToolStatus[];
  now?: number;
}) {
  const { call, refreshAccounts } = useFleet();
  const [problem, setProblem] = useState<string | null>(null);
  const [login, setLogin] = useState<CliAccount | null>(null);
  /** The account whose sheet was opened by adding it. */
  const [added, setAdded] = useState<string | null>(null);
  /** Whether that sign-in went through. One that did not leaves no account
   *  behind: adding was only ever the first half of signing in. */
  const signed = useRef(false);
  const [renaming, setRenaming] = useState<CliAccount | null>(null);
  const [renameText, setRenameText] = useState('');
  const [doomed, setDoomed] = useState<CliAccount | null>(null);
  const [signingOut, setSigningOut] = useState<CliAccount | null>(null);
  /** The account whose sharing is being confirmed, and the one whose share
   *  or unshare is under way: each person's Divan checks the token for real,
   *  which takes a few seconds. */
  const [toShare, setToShare] = useState<CliAccount | null>(null);
  const [sharingId, setSharingId] = useState<string | null>(null);
  /** The tool an account is being added to, while its name is asked for. */
  const [adding, setAdding] = useState<Provider | null>(null);
  const [newLabel, setNewLabel] = useState('');
  const [creating, setCreating] = useState(false);
  const [addProblem, setAddProblem] = useState<string | null>(null);
  const [more, setMore] = useState<'pool' | 'move' | null>(null);
  const online = slot.status === 'online';

  // A failed read is kept on the slot (`accountsError`) and said below; this
  // page's own `problem` is for the buttons on it.
  const reload = useCallback(() => {
    refreshAccounts(hostKey).catch(() => {});
  }, [hostKey]);

  // Asked again on every reconnect, not only when `online` flips: a socket
  // that drops and comes back between two renders is seen as online twice,
  // with a newer `lastOnline`.
  useEffect(() => { if (online) reload(); }, [hostKey, online, slot.lastOnline]);
  useEffect(() => { setProblem(null); }, [hostKey]);
  const readError = slot.accountsError && !slot.loading.accounts ? slot.accountsError : null;

  const run = async (fn: () => Promise<any>) => {
    setProblem(null);
    try { await fn(); reload(); }
    catch (e) { setProblem(err(e)); }
  };

  /** Share a sign-in with everyone on that Mac, or take it back. Each person's
   *  Divan is asked on its own, so some may have worked and some not: those
   *  that did not are said, with why. */
  const share = (a: CliAccount, type: 'account.share' | 'account.unshare') => {
    setSharingId(a.id);
    void run(async () => {
      const r = await call<ShareResult>(hostKey, type, { account_id: a.id });
      const failed = Object.entries(r?.failed ?? {});
      if (failed.length) {
        setProblem(t('accountShareFailed', { list: failed.map(([who, why]) => `${who} (${why})`).join(', ') }));
      }
    }).finally(() => setSharingId(null));
  };

  const byProvider = useMemo(() => {
    const out = Object.fromEntries(PROVIDERS.map((p) => [p, [] as CliAccount[]])) as Record<Provider, CliAccount[]>;
    for (const a of slot.accounts) out[a.provider]?.push(a);
    return out;
  }, [slot.accounts]);

  const methodsFor = (p: Provider): LoginMethod[] =>
    tools.find((t) => t.provider === p)?.login_methods ?? [];

  // A tool that is not on the computer has no accounts to add; it is installed
  // from its card under Computers.
  const versions = slot.info?.versions as Record<string, string | null> | undefined;
  const isMissing = (p: Provider) => {
    const tool = tools.find((x) => x.provider === p);
    return tool ? !tool.version : !!versions && versions[p] === null;
  };
  const shown = PROVIDERS.filter((p) => byProvider[p].length || !isMissing(p));

  /** Adding an account is only ever the first half of signing one in, so the
   *  sign-in starts on it the moment it exists — the page to open is the first
   *  thing the sheet shows. */
  const add = async () => {
    const label = newLabel.trim();
    if (!adding || !label || creating || !online) return;
    setCreating(true);
    setAddProblem(null);
    try {
      const made: any = await call(hostKey, 'account.create', { provider: adding, label });
      setNewLabel('');
      setAdding(null);
      reload();
      if (made?.id) { signed.current = false; setAdded(made.id); setLogin(made as CliAccount); }
    } catch (e) {
      // Said under the field it is about, not at the top of the page.
      setAddProblem(err(e));
    } finally {
      setCreating(false);
    }
  };

  const group = (p: Provider) => (
    <Group key={p} label={p}>
      {byProvider[p].map((a, i) => (
        <AccountRow
          key={a.id} slot={slot} account={a} now={now} first={i === 0} busy={sharingId === a.id}
          onLogin={() => setLogin(a)}
          onLogout={() => setSigningOut(a)}
          onRename={() => { setRenaming(a); setRenameText(a.label); }}
          onDelete={() => setDoomed(a)}
          onShare={() => setToShare(a)}
          onUnshare={() => share(a, 'account.unshare')}
        />
      ))}
      <Row
        first={!byProvider[p].length} icon={P.plus}
        title={<span style={{ color: T.ink2 }}>{t('prefsAddAccount', { tool: TOOL_NAMES[p] ?? p })}</span>}
        onClick={online ? () => { setAdding(p); setAddProblem(null); } : undefined}
      />
    </Group>
  );
  const plan = planLine(slot, now);

  return (
    <>
      <PageHead
        title={t('accounts')}
        right={
          <>
            {slot.loading.accounts && <Spinner size={13} color={T.ink3} />}
            {!!plan && <span data-plan style={{ fontSize: 13.5, color: T.ink2 }}>{plan}</span>}
          </>
        }
      />

      {problem && <Aside tone="warn">{problem}</Aside>}
      {online && readError && (
        <Aside tone="warn">{t('preferenTheAccountsCouldNot', { readError })}</Aside>
      )}
      {!online && <Aside>{t('preferenThisComputerIsOffline')}</Aside>}
      {online && !slot.accounts.length && !slot.loading.accounts && !slot.accountsError && (
        <Aside>{t('preferenNoAccountsOnThis')}</Aside>
      )}

      <Columns>
        <Column>{shown.slice(0, 1).map(group)}</Column>
        <Column>
          {shown.slice(1).map(group)}
          <Group label={t('machineMore')}>
            <Row first title={t('prefsAccountPool')} note={t('prefsAccountPoolNote')} chevron
              onClick={() => setMore('pool')} />
            <Row title={t('moveSignIn')} chevron onClick={() => setMore('move')} />
          </Group>
        </Column>
      </Columns>

      {more === 'pool' && (
        <Modal onClose={() => setMore(null)} width={560}>
          <ModalHead title={t('prefsAccountPool')} onClose={() => setMore(null)} />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: '16px 20px 20px', overflowY: 'auto' }}>
            <Pool hosts={{ [hostKey]: slot }} order={[hostKey]} />
          </div>
        </Modal>
      )}

      {more === 'move' && (
        <Modal onClose={() => setMore(null)} width={440}>
          <ModalHead title={t('moveSignIn')} onClose={() => setMore(null)} />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: '16px 20px 18px' }}>
            <div style={{ fontSize: 13.5, lineHeight: 1.5, color: T.ink2 }}>{t('prefsMoveBody')}</div>
            <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
              <Button label={t('divanClose')} onClick={() => setMore(null)} />
            </div>
          </div>
        </Modal>
      )}

      {adding && (
        <Modal onClose={() => setAdding(null)} width={440}>
          <ModalHead title={t('prefsAddAccount', { tool: TOOL_NAMES[adding] ?? adding })} onClose={() => setAdding(null)} />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: '16px 20px 18px' }}>
            <Field value={newLabel} onChange={(v) => { setNewLabel(v); setAddProblem(null); }}
              autoFocus placeholder={t('accountNameHint')} onEnter={add} />
            <div style={{ fontSize: 12.5, lineHeight: 1.45, color: addProblem ? T.red : T.ink3 }}>
              {addProblem ?? t('preferenNameANewAccount')}
            </div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <Button face="outline" label={t('cancel')} onClick={() => setAdding(null)} />
              <Button label={creating ? t('creatingAccount') : t('preferenAdd')}
                disabled={!online || creating || !newLabel.trim()} onClick={add} />
            </div>
          </div>
        </Modal>
      )}

      {login && (
        <LoginSheet
          hostKey={hostKey} account={login} methods={methodsFor(login.provider)}
          auto={added === login.id}
          taken={slot.accounts
            .filter((a) => a.id !== login.id && a.provider === login.provider && a.logged_in)
            .map((a) => ({ detail: a.detail, name: accountName(a) }))}
          onClose={() => {
            const unborn = added === login.id && !signed.current;
            setLogin(null);
            setAdded(null);
            // The end of a sign-in reaches only the socket that started it, so
            // a reconnect in between loses it: the computer is asked again.
            const id = login.id;
            if (!unborn) { reload(); return; }
            call<{ accounts?: CliAccount[] }>(hostKey, 'account.list', {})
              .then((r) => (r?.accounts ?? []).some((a) => a.id === id && !a.logged_in)
                ? call(hostKey, 'account.delete', { account_id: id }) : undefined)
              .catch(() => {})
              .finally(reload);
          }}
          onFinished={() => { signed.current = true; reload(); }}
        />
      )}

      {renaming && (
        <Modal onClose={() => setRenaming(null)} width={440}>
          <ModalHead title={t('accountName')} subtitle={<span style={mono}>{renaming.id}</span>}
            onClose={() => setRenaming(null)} />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: '16px 20px 18px' }}>
            <Field value={renameText} onChange={setRenameText} autoFocus placeholder={t('accountName')} />
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <Button face="outline" label={t('cancel')} onClick={() => setRenaming(null)} />
              <Button
                label={t('save')} disabled={!renameText.trim()}
                onClick={() => {
                  const a = renaming;
                  setRenaming(null);
                  run(() => call(hostKey, 'account.rename', { account_id: a.id, label: renameText.trim() }));
                }}
              />
            </div>
          </div>
        </Modal>
      )}

      {signingOut && (
        <Confirm
          title={t('signOutAccount')}
          body={t('preferenTheSignInIs', { label: signingOut.label })}
          action={t('signOut')}
          onConfirm={() => {
            const a = signingOut;
            run(() => call(hostKey, 'account.logout', { account_id: a.id }));
          }}
          onClose={() => setSigningOut(null)}
        />
      )}

      {/* A Google sign-in carries the account's Cloud access, and a copy cannot be taken back from here. */}
      {toShare && (
        <Confirm
          title={t('accountShareTitle', { name: accountName(toShare) })}
          body={t(toShare.provider === 'gemini' ? 'accountShareGeminiBody' : 'accountShareBody',
                  { names: (slot.accountSharing?.people ?? []).join(', ') })}
          action={t('accountShare')}
          onConfirm={() => share(toShare, 'account.share')}
          onClose={() => setToShare(null)}
        />
      )}

      {doomed && (
        <Confirm
          title={t('preferenDeleteThisAccount')}
          body={t('preferenTheAccountAndIts', { label: doomed.label })}
          action={t('delete')}
          onConfirm={() => {
            const a = doomed;
            run(() => call(hostKey, 'account.delete', { account_id: a.id }));
          }}
          onClose={() => setDoomed(null)}
        />
      )}
    </>
  );
}

/* ── screen ───────────────────────────────────────────────────────────── */

/** `section` is which of the three this page opens on; an old section's id
 *  opens the one that holds it now (`sectionOf`). */
export function Preferences({ section: opening, onSection, only, now, onScreen, onFolders }: {
  /** The moment the page is drawn at, in seconds: when a sign-in ends is
   *  measured from it. */
  now?: number;
  section?: string | null;
  /** These sections and nothing else, one under the other, with no side menu:
   *  how the tabs of the Machine place draw a section as a page of their own. */
  only?: SectionId[];
  /** Given, the section is the panel's — in the address, so Back and a reload
   *  come back to it — and `section` is the one on screen. */
  onSection?: (section: SectionId) => void;
  /** Open a computer's screen (its card's Screen). */
  onScreen?: (hostKey: string) => void;
  /** Open a computer's folders (its card's Folders). */
  onFolders?: (hostKey: string) => void;
}) {
  const { hosts, order, focus } = useFleet();
  const [own, setOwn] = useState<SectionId>(sectionOf(opening));
  const section = onSection ? sectionOf(opening) : own;
  const setSection = onSection ?? setOwn;
  const held = (focus && hosts[focus]) ? focus : order[0] ?? null;
  const slot = held ? hosts[held] ?? null : null;
  const online = slot?.status === 'online';
  const needsTools = only ? only.some((x) => x !== 'general') : section !== 'general';

  const [tools, setTools] = useState<ToolStatus[]>([]);
  const [npm, setNpm] = useState<boolean | null>(null);
  const heldRef = useRef(held);
  heldRef.current = held;

  // tool.status re-probes the CLIs, so it is asked for once per computer and
  // again after one has been installed from here — never for General alone.
  const loadTools = useCallback(async () => {
    if (!held || !online) return;
    const target = held;
    try {
      const r: any = await toolStatus(target);
      if (heldRef.current !== target) return;
      setTools(r?.tools ?? []);
      setNpm(typeof r?.npm === 'boolean' ? r.npm : null);
    } catch { /* the versions in host.info stand in */ }
  }, [held, online]);

  useEffect(() => { setTools([]); setNpm(null); }, [held]);
  useEffect(() => { if (online && needsTools) loadTools(); }, [loadTools, online, needsTools]);

  const draw = (x: SectionId) => {
    if (x === 'general') return <GeneralSection key={x} hostKey={held} slot={slot} />;
    if (x === 'computers') {
      return <ComputersSection key={x} tools={tools} npm={npm} onTools={loadTools} onScreen={onScreen} />;
    }
    if (x === 'computer') {
      if (!slot || !held) return <Aside key={x}>{t('preferenNoComputerPairedYet')}</Aside>;
      return (
        <ComputerSection key={`${x}:${held}`} hostKey={held} slot={slot} tools={tools} npm={npm} onTools={loadTools}
          onScreen={onScreen} onFolders={onFolders} />
      );
    }
    if (!slot || !held) return <Aside key={x}>{t('preferenNoComputerPairedYet')}</Aside>;
    return <AccountsSection key={`${x}:${held}`} hostKey={held} slot={slot} tools={tools} now={now} />;
  };

  if (only) return <>{only.map(draw)}</>;

  const items: PanelItem[] = SECTIONS.map((x) => ({ key: x.id, label: x.label }));
  return (
    <div className="dv-prefs" style={{
      flex: 1, minWidth: 0, height: '100%', display: 'flex', alignItems: 'stretch',
      overflow: 'hidden', background: T.bg,
    }}>
      <div className="dv-prefs-side" style={{
        flex: 'none', width: SIZE.sidePanel, padding: '28px 12px 28px 20px', overflowY: 'auto',
        borderRight: `1px solid ${T.line}`, boxSizing: 'border-box',
      }}>
        <SidePanel
          title={<span style={{ fontSize: 14, fontWeight: 500, color: T.ink3 }}>{t('settings')}</span>}
          items={items} value={section} onChange={(k) => setSection(k as SectionId)}
          style={{ width: '100%' }}
        />
      </div>

      <div className="dv-prefs-main" style={{ flex: 1, minWidth: 0, overflowY: 'auto', padding: '28px 32px 40px' }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0, maxWidth: 1000 }}>
          {draw(section)}
        </div>
      </div>
    </div>
  );
}
