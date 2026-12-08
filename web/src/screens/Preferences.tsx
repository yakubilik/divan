import { modelEfforts, modelRows } from '../lib/model-settings';
/** This computer: everything one paired machine keeps, and the one setting
 *  that is this browser's.
 *
 *  One level under Settings, and no frame of its own — Web15's drawer has eight
 *  rows and this is the page behind four of them. So the shape is W15's own:
 *  the `260px` column of rows on the left (`SidePanel`, the same part the
 *  drawer itself is navigated by), the page beside it, and every section a run
 *  of cards with W17's rows in them — a thing, a grey line saying what it is,
 *  and one button.
 *
 *  TODO(daemon): the Settings artboard draws several things the protocol does
 *  not carry. They are left off this screen rather than faked:
 *   - "Restart the daemon" — there is no restart request here (Update has one).
 *   - "Open the file" / a config.toml path in the header — no config.path request.
 *   - Storage (2.2 GB) — nothing reports disk usage.
 *   - Notifications — push is per device and the panel has no push registration.
 *   - Security: the dangerous-command list and the denied-path list. host.info
 *     carries `roots` and nothing else, so only roots are shown.
 *   - Accounts: "Move a sign-in" (account.export/import exist, but moving a
 *     sign-in between two computers is its own flow and is not built here).
 *   - "make default" — is_default is derived from the account having no home
 *     folder; there is no request that sets it.
 */
import { Fragment, useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import { SIZE, T, toneColours, useTheme, type Tone } from '../lib/theme';
import { Icon, P, Spinner, mono } from '../ui/kit';
import {
  Button, Card, Cell, Choice, FieldRow, Note, Quoted, Row, SectionHeader, Select, SidePanel,
  StatusDot, Tag, Well, Write, type PanelItem,
} from '../ui/divan';
import { Modal, ModalHead } from '../components/Modal';
import { HandoverView } from '../components/Handover';
import { ProviderMark } from '../components/Sidebar';
import { hostAddr, onAnyEvent, useFleet, type HostSlot } from '../lib/fleet';
import { defaultAgent, hostDefaults, newChatCwd, providerDefaults, resolveDefaults, usePrefs } from '../lib/prefs';
import { installTool, listAgents, pairComputer, parsePairing, setDefaultCwd, toolStatus } from '../lib/actions';
import {
  availability, cloudSpeechAllowed, setCloudSpeechAllowed, dictateEngine, dictateLang, install, langChoices, langName,
  setDictateEngine, setDictateLang, support, type Availability, type EnginePref,
} from '../lib/dictate';
import { errText, LANG_LABEL, LANG_PREFS, langPref, packText, setLangPref, t } from '../lib/i18n';
import { talkLang } from '../lib/talk';
import { useLang } from '../lib/use-lang';
import { ago, tilde, until, uptime, windowName } from '../lib/format';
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

export type SectionId = 'hosts' | 'accounts' | 'defaults' | 'tools' | 'appearance' | 'security' | 'about';

const SECTIONS: { id: SectionId; label: string; icon: string }[] = [
  { id: 'hosts', get label() { return t('shellComputers'); }, icon: P.cpu },
  { id: 'accounts', get label() { return t('accounts'); }, icon: P.agent },
  { id: 'defaults', get label() { return t('preferenNewChatDefaults'); }, icon: P.plus },
  { id: 'tools', get label() { return t('shellTools'); }, icon: P.bolt },
  { id: 'appearance', get label() { return t('preferenAppearance'); }, icon: P.eye },
  { id: 'security', get label() { return t('shellSecurity'); }, icon: P.shield },
  { id: 'about', get label() { return t('shellAbout'); }, icon: P.layout },
];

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

/** A connection as one of the six states the design colours. */
function hostState(slot: HostSlot): { state: 'running' | 'asking' | 'stuck' | 'quiet'; tone: Tone } {
  if (slot.status === 'online') return { state: 'running', tone: 'run' };
  if (slot.status === 'connecting') return { state: 'asking', tone: 'amber' };
  if (slot.status === 'unauthorized') return { state: 'stuck', tone: 'red' };
  return { state: 'quiet', tone: 'ink3' };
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

/** One fact about a computer: what it is, and what it says. W14 W8's panel row,
 *  which is the shape the whole of this screen's detail is written in. */
function KV({ k, v, code }: { k: string; v: React.ReactNode; code?: boolean }) {
  return (
    <FieldRow
      label={k}
      value={code ? <span style={mono}>{v}</span> : v}
      style={{ padding: '9px 18px' }}
    />
  );
}

/** What stands over a section of this page: its name, a sentence saying what
 *  the section is for, and whatever button belongs to the whole of it. */
function Head({ title, hint, right, under }: {
  title: string; hint?: string; right?: React.ReactNode;
  /** A section of a page that already has a head: its name at a card's size. */
  under?: boolean;
}) {
  return (
    <>
      <SectionHeader kind={under ? 'title' : 'page'} title={title} style={under ? { marginTop: 10 } : undefined}>
        {!!right && <span style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>{right}</span>}
      </SectionHeader>
      {!!hint && (
        <div style={{ fontSize: 14, lineHeight: 1.5, color: T.ink2, maxWidth: 620 }}>{hint}</div>
      )}
    </>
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

const pct = (v: number) => `${Math.round(v * 100)}%`;

/** How full a plan window is, in the three tones a reading takes. */
const limitTone = (u: number): Tone => (u >= 0.9 ? 'red' : u >= 0.6 ? 'amber' : 'run');

/* ── login ────────────────────────────────────────────────────────────── */

/** The way a tool signs in when the computer has not yet said which it offers:
 *  the one it would pick itself. */
const FIRST_METHOD: Record<Provider, string> = { claude: 'subscription', codex: 'device', gemini: 'google' };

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
  // Before the computer has said which ways it offers, the one it would pick
  // itself.
  const options = methods.length ? methods : [{ id: FIRST_METHOD[account.provider] ?? 'subscription' }];
  const [method, setMethod] = useState<LoginMethod>(options[0]);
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
  // A Claude subscription is signed in by the computer's own browser: the
  // address is all it needs to have Claude e-mail a code, and the code is all
  // that comes back from here (daemon mail_signin.py).
  const mailed = account.provider === 'claude' && method.id === 'subscription';
  const mailCode = !!prompt?.mail;

  // The daemon sends login events only down the socket that asked for the
  // login, which is this computer's one client — so the fleet tap is enough.
  useEffect(() => {
    return onAnyEvent((k, ev) => {
      if (k !== hostKey) return;
      const d: any = ev.data || {};
      if (d.account_id !== account.id) return;
      if (ev.event === 'account.login.prompt') go({ type: 'prompt', prompt: d as LoginPrompt });
      if (ev.event === 'account.login.done') {
        go({ type: 'done', ok: !!d.ok, detail: d.detail, why: d.ok ? null : errText(d.error_code, d.error) });
        if (d.ok) onFinished();
      }
    });
  }, [hostKey, account.id]);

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
                    on={m.id === method.id} onPick={() => setMethod(m)}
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

/** A computer's own address; one reached through another's gateway says so. */
function addrText(cfg: HostConfig): string {
  const a = hostAddr(cfg);
  return `${a.host}:${a.port}` + (cfg.via ? ` · ${t('throughHost', { host: cfg.host })}` : '');
}

/* ── sections ─────────────────────────────────────────────────────────── */

function HostsSection() {
  const { hosts, order, removeHost } = useFleet();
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
      <Head
        title={t('shellComputers')}
        hint={t('removeHostHint')}
      />
      {removal && <div role="status">{removal}</div>}

      {order.map((k) => {
        const slot = hosts[k];
        if (!slot) return null;
        const info = slot.info;
        const st = hostState(slot);
        return (
          <Card key={k} inset={false}>
            <Row
              first icon={P.cpu} mark title={info?.name || slot.cfg.name}
              meta={hostDetail(slot)} tone={st.tone}
              lead={<Well icon={P.cpu} />}
              right={
                <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <StatusDot state={st.state} hollow={slot.status !== 'online'} />
                  <Button small face="outline" label={t('remove')} disabled={removing} onClick={() => setDoomed(k)} />
                </span>
              }
            />
            <KV k={t('preferenAddress')} v={addrText(slot.cfg)} code />
            <KV k={t('chatDetaToken')} v={t('preferenKeptInThePanel')} code />
            <KV k={t('sidebarDaemon')} v={info?.daemon_version ?? t('machineNotReported')} code />
            <KV k={t('preferenSystem')} v={info ? `${info.os} ${info.os_version}` : t('machineNotReported')} code />
            <KV k={t('preferenUptime')} v={info ? uptime(info.uptime_s) : t('machineNotReported')} code />
            <KV k={t('preferenOpenSessions')} v={info ? String(info.active_sessions) : t('machineNotReported')} code />
            <KV k={t('preferenDevices')} v={info ? String(info.connected_devices) : t('machineNotReported')} code />
          </Card>
        );
      })}

      <Head
        title={t('pairAddTitle')}
        hint={t('preferenRunDivanPairOn')}
      />
      <Card>
        <Field
          value={text} lines={3}
          onChange={(v) => { setText(v); setProblem(null); }}
          placeholder={t('preferenDivanPairHostPort')}
        />
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <span style={{ flex: 1, fontSize: 12.5, color: problem ? T.red : T.ink3 }}>
            {problem ?? t('preferenTheTokenInThat')}
          </span>
          <Button label={t('preferenAdd')} onClick={add} disabled={!text.trim()} />
        </div>
      </Card>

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

function AccountCard({ slot, account, now, busy, onLogin, onLogout, onRename, onDelete, onShare, onUnshare }: {
  slot: HostSlot;
  /** The moment the panel is drawn at, in seconds. */
  now: number;
  account: CliAccount;
  /** A share or unshare of this account is under way. */
  busy?: boolean;
  onLogin: () => void;
  onLogout: () => void;
  onRename: () => void;
  onDelete: () => void;
  onShare: () => void;
  onUnshare: () => void;
}) {
  // Only a window the tool reported: an empty figure would be a claim the
  // daemon never made.
  const windows = (slot.limits[account.id] ?? [])
    .filter((w) => typeof w.utilization === 'number')
    .sort((x, y) => (y.utilization ?? 0) - (x.utilization ?? 0));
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
  return (
    <Card inset={false}>
      {/* W16's row, laid out by the stylesheet (`.dv-acct`) so that what can be
          done to a sign-in drops under its name on a phone instead of running
          off the card. */}
      <div className={ending ? 'dv-acct dv-tinted' : 'dv-acct'}
        style={{ background: ending ? toneColours(tone).bg : undefined }}>
        <span className="dv-acct-who">
          <ProviderMark provider={account.provider} dim={!account.logged_in} />
          <span style={{ flex: 1, minWidth: 0 }}>
            <span style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, fontSize: 14, fontWeight: 600 }}>
              <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {accountName(account)}
              </span>
              {account.has_key && <Tag label={t('preferenApiKey')} />}
              {!!shared && <Tag label={shared} />}
            </span>
            <span style={{
              display: 'block', fontSize: 12, color: T.ink3, marginTop: 2,
              whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
            }}>{account.logged_in ? (account.detail || t('preferenSignedIn')) : t('fieldsNotSignedIn')}</span>
          </span>
        </span>
        {/* One button that stands out — the one this row is waiting for — and
            the rest as quiet words beside it. */}
        <span className="dv-acct-acts">
          <span style={{ ...mono, fontSize: 12.5, fontWeight: 500, color: toneColours(tone).fg, whiteSpace: 'nowrap' }}>
            {ending ? signInWords(account, now, leftWords) : account.logged_in ? t('preferenSignedIn') : t('machineSignedOut')}
          </span>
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
      {/* What is left of the plan, as one line: the bars are a page of their
          own (Accounts › Quota thresholds). */}
      {windows.length > 0 && (
        <div style={{
          display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap',
          padding: '10px 18px 12px', borderTop: `1px solid ${T.line}`,
        }}>
          <span style={{ fontSize: 12.5, color: T.ink3 }}>{t('preferenPlanUsed')}</span>
          {windows.map((w) => {
            const u = Math.max(0, Math.min(1, w.utilization ?? 0));
            return (
              <Tag key={w.window} tone={u >= 0.6 ? limitTone(u) : 'ink3'}
                label={`${windowName(w.window)} ${pct(u)}${w.resets_at ? ` · ${t('resetsIn', { until: until(w.resets_at) })}` : ''}`} />
            );
          })}
        </div>
      )}
    </Card>
  );
}

function AccountsSection({ hostKey, slot, tools, onTools, now = Date.now() / 1000 }: {
  hostKey: string; slot: HostSlot; tools: ToolStatus[];
  now?: number;
  /** Read the tools again, after one has been installed from here. */
  onTools?: () => void;
}) {
  const [installing, setInstalling] = useState<Provider | null>(null);
  const [installed, setInstalled] = useState<string | null>(null);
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
  const [newProvider, setNewProvider] = useState<Provider>('claude');
  const [newLabel, setNewLabel] = useState('');
  const [adding, setAdding] = useState(false);
  const [addProblem, setAddProblem] = useState<string | null>(null);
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

  // Which tool is not on the computer: its own tool report where that has been
  // read, otherwise the versions it reports with its info.
  const missing = PROVIDERS.filter((p) => {
    const tool = tools.find((x) => x.provider === p);
    if (tool) return !tool.version;
    const v = slot.info?.versions as Record<string, string | null> | undefined;
    // A daemon from before a tool does not name it: that is not a tool to
    // install from here, it is one that computer cannot run yet.
    return !!v && v[p] === null;
  });
  // An account can only be added to a tool that is there.
  const addable = PROVIDERS.filter((p) => !missing.includes(p));
  const adds = addable.length ? addable : PROVIDERS;
  const addTo: Provider = adds.includes(newProvider) ? newProvider : adds[0];

  /** Adding an account is only ever the first half of signing one in, so the
   *  sign-in starts on it the moment it exists — the page to open is the first
   *  thing the sheet shows. It used to appear as one more row somewhere down
   *  the list, signed out, with its own button to find. */
  const add = async () => {
    const label = newLabel.trim();
    if (!label || adding || !online) return;
    setAdding(true);
    setAddProblem(null);
    try {
      const made: any = await call(hostKey, 'account.create', { provider: addTo, label });
      setNewLabel('');
      reload();
      if (made?.id) { signed.current = false; setAdded(made.id); setLogin(made as CliAccount); }
    } catch (e) {
      // Said under the field it is about, not at the top of the page.
      setAddProblem(err(e));
    } finally {
      setAdding(false);
    }
  };

  return (
    <>
      <Head
        title={t('accounts')}
        right={
          <>
            {slot.loading.accounts && <Spinner size={13} color={T.ink3} />}
            <Button small face="outline" label={t('fleetRefresh')} onClick={reload} disabled={!online} />
          </>
        }
      />

      {problem && <Aside tone="warn">{problem}</Aside>}
      {online && readError && (
        <Aside tone="warn">{t('preferenTheAccountsCouldNot', { readError })}</Aside>
      )}
      {!online && <Aside>{t('preferenThisComputerIsOffline')}</Aside>}

      {/* Adding one is first: it is what a person most often comes here to do,
          and under a long list of plan bars it was a scroll away (7 Nov 2026).
          One line: which tool, what to call it, and the sign-in follows. */}
      <Card>
        <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
          {/* A choice only where there is more than one tool to add one to. */}
          {adds.length > 1 && (
            <Choice
              label={t('toolRow')} value={addTo}
              options={adds.map((x) => ({ key: x, label: TOOL_NAMES[x] ?? x }))}
              onChange={setNewProvider}
            />
          )}
          {/* Never narrower than a name can be typed into: on a phone it takes a
              line of its own under the tool. */}
          <div style={{ flex: '1 1 200px', minWidth: 140 }}>
            <Field
              value={newLabel} onChange={(v) => { setNewLabel(v); setAddProblem(null); }}
              placeholder={t('accountNameHint')} onEnter={add}
            />
          </div>
          <Button label={adding ? t('creatingAccount') : t('preferenAdd')} disabled={!online || adding || !newLabel.trim()} onClick={add} />
        </div>
        <div style={{ fontSize: 12.5, lineHeight: 1.45, color: addProblem ? T.red : T.ink3 }}>
          {addProblem ?? t('preferenNameANewAccount')}
        </div>
      </Card>

      {PROVIDERS.map((p) => (
        byProvider[p].length ? (
          <div key={p} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <Mark>{p}</Mark>
            {byProvider[p].map((a) => (
              <AccountCard
                key={a.id} slot={slot} account={a} now={now} busy={sharingId === a.id}
                onLogin={() => setLogin(a)}
                onLogout={() => setSigningOut(a)}
                onRename={() => { setRenaming(a); setRenameText(a.label); }}
                onDelete={() => setDoomed(a)}
                onShare={() => setToShare(a)}
                onUnshare={() => share(a, 'account.unshare')}
              />
            ))}
          </div>
        ) : null
      ))}

      {online && !slot.accounts.length && !slot.loading.accounts && !slot.accountsError && (
        <Aside>{t('preferenNoAccountsOnThis')}</Aside>
      )}

      {/* A tool that is not on the computer is not something wrong with it —
          plenty of computers run only some of them — so it is a quiet row under
          the sign-ins with the one button that changes it, not a warning over
          them (26 Nov 2026). */}
      {!!installed && <Aside>{installed}</Aside>}
      {missing.map((p) => (
        <Card key={`missing-${p}`} inset={false}>
          <Row
            first lead={<ProviderMark provider={p} dim />}
            title={TOOL_NAMES[p] ?? p} note={t('preferenNotInstalledOnThis')}
            right={<Button small face="outline" label={installing === p ? t('installing') : t('install')}
              disabled={!!installing || !online}
              onClick={() => {
                setInstalling(p);
                setInstalled(null);
                run(async () => {
                  const r: any = await installTool(hostKey, p);
                  setInstalled(r?.already ? t('preferenWasAlreadyThere', { p }) : t('toolInstalled', { p, version: r?.version ?? '' }).trim());
                }).finally(() => { setInstalling(null); onTools?.(); });
              }} />}
          />
        </Card>
      ))}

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

function ToolsSection({ tools, npm, loading, problem, onReload, under }: {
  tools: ToolStatus[]; npm: boolean | null; loading: boolean;
  problem: string | null; onReload: () => void;
  /** Drawn as a card of This computer rather than as a page of its own: one
   *  row a tool, and nothing a person cannot act on. */
  under?: boolean;
}) {
  if (under) {
    return (
      <>
        <Head under title={t('shellTools')}
          right={<Button small face="outline" label={loading ? t('fleetReading') : t('fleetRefresh')}
            onClick={onReload} disabled={loading} />} />
        {problem && <Aside tone="warn">{problem}</Aside>}
        <Card inset={false}>
          {tools.map((tool, i) => (
            <Row
              key={tool.provider} first={i === 0}
              lead={<ProviderMark provider={tool.provider} dim={!tool.version} />}
              title={TOOL_NAMES[tool.provider] ?? tool.provider}
              note={tool.version ? (tool.path ? tilde(tool.path) : undefined) : t('preferenInstallItFromAccounts')}
              meta={tool.version ? t('preferenVersion', { version: tool.version }) : t('newChatNotInstalled')}
              tone={tool.version ? undefined : 'ink3'}
            />
          ))}
          {!tools.length && (
            <div style={{ padding: '14px 18px', fontSize: 13, color: T.ink2 }}>
              {loading ? t('preferenReadingTheToolsOn') : t('preferenNoToolInformation')}
            </div>
          )}
          {npm === false && (
            <Row title="npm" note={t('preferenWithoutItATool')} meta={t('preferenMissing')} tone="amber" />
          )}
        </Card>
      </>
    );
  }
  return (
    <>
      <Head
        title={t('shellTools')}
        hint={t('preferenTheCommandLineTools')}
        right={<Button small face="outline" label={loading ? t('fleetReading') : t('fleetRefresh')}
          onClick={onReload} disabled={loading} />}
      />

      {problem && <Aside tone="warn">{problem}</Aside>}

      {tools.map((tool) => (
        <Card key={tool.provider} inset={false}>
          <Row
            first
            lead={<ProviderMark provider={tool.provider} dim={!tool.version} />}
            title={tool.provider}
            note={tool.version ? t('preferenVersion', { version: tool.version }) : t('preferenNotInstalledOnThis2')}
            meta={tool.version ? t('preferenInstalled') : t('preferenAbsent')}
            tone={tool.version ? 'run' : 'ink3'}
            right={<StatusDot state={tool.version ? 'running' : 'quiet'} hollow={!tool.version} />}
          />
          {tool.path && <KV k={t('preferenPath')} v={tilde(tool.path)} code />}
          {!!tool.login_methods?.length && (
            <KV
              k={t('preferenSignInMethods')}
              v={
                <span style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  {tool.login_methods.map((m) => (
                    <Tag key={m.id} label={methodName(m.id)} />
                  ))}
                </span>
              }
            />
          )}
        </Card>
      ))}

      {!tools.length && !loading && !problem && <Aside>{t('preferenNoToolInformation')}</Aside>}

      <Card inset={false}>
        <Row
          first icon={P.bolt} title="npm"
          note={t('preferenNeededToInstallA')}
          meta={npm == null ? t('machineNotReported') : npm ? t('preferenPresent') : t('preferenMissing')}
          tone={npm ? 'run' : 'ink3'}
        />
      </Card>
      {npm === false && <Aside>{t('preferenWithoutNpmTheTools')}</Aside>}
    </>
  );
}

/** One setting (Web15 W18): its name over a grey line saying what it does, and
 *  its answer at the end of the row — a `Choice`, a `Select`, or a mono word
 *  where the answer is not the panel's to change. The layout is the
 *  stylesheet's (`.dv-setting`), so that the answer can drop under the name on
 *  a phone instead of squeezing it. */
function Setting({ title, note, first, meta, tone, children }: {
  title: string; note?: React.ReactNode; first?: boolean;
  meta?: string | null; tone?: Tone; children?: React.ReactNode;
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

/** Where the New chat dialog gets its opening answers. The tool, model,
 *  effort and sign-in are this panel's own; the folder is the computer's
 *  (`host.default_cwd`), so the phone's new chats open in the same one.
 *
 *  One card, a row a setting, its answer at the end of the row. It was every
 *  account, every model and every folder as a list of its own — three screens
 *  of rows to read past for the one that was already right (26 Nov 2026). */
function DefaultsSection({ hostKey, slot }: { hostKey: string; slot: HostSlot }) {
  const { refreshAccounts } = useFleet();
  const defaults = usePrefs((s) => hostDefaults(s.defaults, hostKey));
  const setDefaults = usePrefs((s) => s.setDefaults);
  const setProviderDefaults = usePrefs((s) => s.setProviderDefaults);
  const online = slot.status === 'online';
  // The folder is the computer's answer: what it says now, and whether
  // somebody chose it or it is simply the first root.
  const folder = newChatCwd(slot.info);
  const chosen = !!slot.info?.default_cwd_chosen;
  const [folderErr, setFolderErr] = useState<string | null>(null);
  const pickFolder = (cwd: string | null) => {
    setFolderErr(null);
    setDefaultCwd(hostKey, cwd).catch((e) => setFolderErr(err(e)));
  };
  const firstRoot = slot.info?.roots?.[0] ?? null;

  // Same reason AccountsSection asks: account.list shells out to the CLIs, so
  // it is asked for once and only re-asked when something needs it.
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
  const absent = online ? t('preferenNoneOnThisComputer') : t('preferenTheComputerIsOffline');
  // Which agents exist is a question for that computer and that sign-in — an
  // account's folder holds the ones installed under it — so the list is read
  // again when either changes. Only what was installed through the app: the
  // same list the command bar's chip and the New chat dialog offer.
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
  // The folders, with the one in use among them even where the list has not
  // been read yet — a list that cannot show its own answer shows a wrong one.
  const folders = [
    { key: '', label: firstRoot ? t('preferenTheFirstRoot', { tilde: tilde(firstRoot) }) : t('preferenTheComputerSFirst') },
    ...slot.projects.map((pr) => ({ key: pr.path, label: tilde(pr.path) })),
  ];
  if (chosen && folder && !folders.some((f) => f.key === folder)) folders.push({ key: folder, label: tilde(folder) });

  return (
    <>
      <Head
        title={t('preferenNewChatDefaults')}
        hint={t('preferenWhatANewChat')}
      />

      <Card inset={false} style={{ padding: '4px 0' }}>
        {/* A choice only where there is more than one tool to choose between. */}
        {installed.length > 1 && (
          <Setting first title={t('toolRow')} note={t('preferenTheRowsUnderIt')}>
            <Choice
              label={t('toolRow')} value={provider}
              options={installed.map((x) => ({ key: x, label: TOOL_NAMES[x] ?? x }))}
              onChange={(x) => setDefaults(hostKey, { provider: x })}
            />
          </Setting>
        )}
        <Setting
          first={installed.length <= 1} title={t('chatDetaAgent')} note={t('preferenWhoAnswersANew')}
          meta={agents ? null : online ? t('preferenReading') : absent}
        >
          {!!agents && (
            <Select
              label={t('chatDetaAgent')} value={agent?.id ?? ''}
              options={[...agents.map((a) => ({ key: a.id, label: a.label || a.name })),
                        { key: '', label: t('prefsNoAgent') }]}
              // "No agent" is a real answer and is kept as one (`null`), so it
              // is not turned back into Hermes the next time.
              onChange={(v) => setDefaults(hostKey, { lastAgent: v || null })}
            />
          )}
        </Setting>
        <Setting title={t('accountOptions')} meta={accounts.length ? null : absent}>
          {!!accounts.length && (
            <Select
              label={t('accountOptions')} value={now.account_id ?? ''}
              options={accounts.map((a) => ({
                key: a.is_default ? '' : a.id,
                label: a.logged_in && a.detail && !a.is_default ? `${accountName(a)} · ${a.detail}` : accountName(a),
              }))}
              onChange={(v) => setProviderDefaults(hostKey, provider, { account_id: v })}
            />
          )}
        </Setting>
        <Setting title={t('modelRow')} meta={models.length ? null : absent}>
          {!!models.length && (
            <Select
              label={t('modelRow')} value={now.model ?? ''}
              options={models.map((m) => ({ key: m.id, label: m.label || m.id }))}
              onChange={(v) => setProviderDefaults(hostKey, provider, { model: v })}
            />
          )}
        </Setting>
        {!!modelEfforts(pc, now.model).length && (
          <Setting title={t('effortRow')}>
            <Choice
              label={t('effortRow')} value={now.effort ?? ''}
              options={modelEfforts(pc, now.model).map((e) => ({ key: e, label: e }))}
              onChange={(e) => setProviderDefaults(hostKey, provider, { effort: e })}
            />
          </Setting>
        )}
        {pc?.default_perm_mode ? (
          // The computer decides this one, and a control that changed a word
          // nothing reads would be a lie: the mode is picked per chat.
          <Setting
            title={t('preferenPermissions')}
            note={now.perm_mode === 'bypass'
              ? t('preferenNoPermissionQuestionsThe')
              : t('preferenThisComputerSDefault')}
            meta={pc.default_perm_mode} tone={now.perm_mode === 'bypass' ? 'amber' : undefined}
          />
        ) : !!pc?.perm_modes?.length && (
          <Setting
            title={t('preferenPermissions')}
            note={now.perm_mode === 'bypass' ? t('preferenNoPermissionQuestionsThe2') : undefined}
          >
            <Choice
              label={t('permRow')} value={now.perm_mode ?? ''}
              options={pc.perm_modes.map((m) => ({ key: m, label: m }))}
              onChange={(m) => setProviderDefaults(hostKey, provider, { perm_mode: m })}
            />
          </Setting>
        )}
        <Setting title={t('folder')} note={t('preferenKeptOnTheComputer')}>
          <Select
            label={t('newChatProjectFolder')} value={chosen && folder ? folder : ''} disabled={!online}
            options={folders} onChange={(v) => pickFolder(v || null)}
          />
        </Setting>
      </Card>
      {folderErr && <Aside tone="warn">{folderErr}</Aside>}
    </>
  );
}

function SecuritySection({ slot, under }: { slot: HostSlot; under?: boolean }) {
  const roots = slot.info?.roots ?? [];
  return (
    <>
      <Head
        under={under}
        title={under ? t('preferenFoldersAnAgentMay') : t('shellSecurity')}
        hint={under ? undefined : t('preferenChatsCanOnlyOpen')}
      />

      {!under && <Mark>{t('preferenAllowedRoots')}</Mark>}
      <Card inset={false}>
        {roots.length ? roots.map((root, i) => (
          <Row key={root} first={i === 0} icon={P.folder} mark title={tilde(root)} />
        )) : (
          <div style={{ padding: '14px 18px', fontSize: 13, color: T.ink2 }}>
            {slot.status === 'online' ? t('preferenThisComputerReportedNo') : t('preferenTheComputerIsOffline2')}
          </div>
        )}
      </Card>

      {under ? (
        <div style={{ fontSize: 12.5, lineHeight: 1.5, color: T.ink3, padding: '0 2px' }}>
          {t('preferenEnforcedOnTheComputer')}
        </div>
      ) : (
        <Aside>
          {t('preferenTheRootsComeFrom')}
        </Aside>
      )}
    </>
  );
}

function AboutSection({ slot, whole }: {
  slot: HostSlot;
  /** The page is all of This computer: the tools have a card of their own
   *  under this one, so their versions are not said twice. */
  whole?: boolean;
}) {
  const info = slot.info;
  const st = hostState(slot);
  return (
    <>
      <Head title={whole ? t('shellThisComputer') : t('shellAbout')} hint={whole ? undefined : t('preferenTheDaemonRunningOn')} />
      <Card inset={false}>
        <Row
          first icon={P.cpu} mark title={info?.name || slot.cfg.name}
          meta={hostDetail(slot)} tone={st.tone}
          right={<StatusDot state={st.state} hollow={slot.status !== 'online'} />}
        />
        <KV k={t('preferenDaemonVersion')} v={info?.daemon_version ?? t('machineNotReported')} code />
        <KV k={t('preferenSystem')} v={info ? `${info.os} ${info.os_version}` : t('machineNotReported')} code />
        <KV k={t('preferenUptime')} v={info ? uptime(info.uptime_s) : t('machineNotReported')} code />
        <KV k={t('preferenDevices')} v={info ? String(info.connected_devices) : t('machineNotReported')} code />
        <KV k={t('preferenOpenSessions')} v={info ? String(info.active_sessions) : t('machineNotReported')} code />
        <KV k={t('preferenAddress')} v={addrText(slot.cfg)} code />
        {!whole && <KV k={t('preferenClaude')} v={info?.versions?.claude ?? t('newChatNotInstalled')} code />}
        {!whole && <KV k={t('preferenCodex')} v={info?.versions?.codex ?? t('newChatNotInstalled')} code />}
        {!whole && <KV k={t('preferenGemini')} v={info?.versions?.gemini ?? t('newChatNotInstalled')} code />}
        {info?.transcription != null && (
          <KV k={t('preferenTranscription')} v={info.transcription ? t('chatPaneOn') : t('preferenOff')} code />
        )}
      </Card>
    </>
  );
}

/* ── appearance ───────────────────────────────────────────────────────── */

/** The one setting on this screen that belongs to the browser rather than to a
 *  computer: Divan is drawn in both themes (Web12 and Web13 are the same
 *  desktop screens dark and light) and which one is on screen is the reader's,
 *  not the daemon's. It follows the computer until it is told not to, and then
 *  it is remembered — a theme that resets every morning is not a setting. */
/** Dictation is this browser's, like the theme: the microphone is its, the
 *  speech model is its, and the language somebody speaks is not a fact about
 *  any of the computers in the list. The reason it is a setting at all rather
 *  than a guess is that the panel's own copy is English and pinned, so the
 *  buttons say nothing about what is spoken into them — and a model fetched for
 *  the wrong language is a few hundred megabytes of nothing.
 *
 *  The line under it is the honest state of the engines (`lib/dictate.ts`),
 *  because they are not interchangeable: the computer's whisper gets the words
 *  right and hands them over as they are spoken where it takes `/talk` and a
 *  phrase at a time where it does not, the browser's own model shows them as
 *  they are spoken, and the browser's cloud service sends the audio to
 *  its maker. Which one you get is worth being told before you talk, not
 *  after — and where there is a choice between the first and the rest, it is
 *  offered.
 */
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
      <Setting title={t('cloudSpeechAllow')}>
        <label>
          <input type="checkbox" checked={cloud} onChange={(e) => {
            setCloudSpeechAllowed(e.target.checked); setCloud(cloudSpeechAllowed());
          }} />
          {t('cloudSpeechConsent')}
        </label>
      </Setting>
      <Setting title={t('preferenDictationLanguage')}>
        <Select
          label={t('preferenDictationLanguage')} value={lang}
          options={langChoices(lang).map((tag) => ({ key: tag, label: `${langName(tag)} · ${tag}` }))}
          onChange={pick}
        />
      </Setting>
      {/* A choice only where there are two things to choose between. */}
      {s.secure && canWhisper && s.capture && s.speech && (
        <Setting title={t('preferenDictationRunsOn')}>
          <Choice
            label={t('preferenEngine')} value={engine}
            options={[{ key: 'computer' as const, label: t('engineComputer') },
                      { key: 'browser' as const, label: t('engineBrowser') }]}
            onChange={pickEngine}
          />
        </Setting>
      )}
      {/* Which engine hears you is worth being told before you talk: one line,
          and the one button it sometimes needs. */}
      <div className="dv-setting" style={{ borderTop: `1px solid ${T.line}` }}>
        <span className="dv-setting-what" style={{ fontSize: 13, lineHeight: 1.5, color: T.ink2 }}>{line}</span>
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

/** Settings › Language: System (this browser's language), English or Turkish.
 *  Kept in this browser; the words of a language other than English are the
 *  computer's pack (lib/i18n.ts). */
export function LanguageRow() {
  const lang = useLang();
  const choice = langPref();
  const missing = lang !== 'en' && !packText(lang, 'language');
  return (
    <Setting title={t('language')} note={t(missing ? 'langNoPack' : 'langNote')}>
      <Choice
        label={t('language')} value={choice}
        options={LANG_PREFS.map((key) => ({ key, label: t(LANG_LABEL[key]) }))}
        onChange={(v) => setLangPref(v)}
      />
    </Setting>
  );
}

export function AppearanceSection() {
  const { choice, scheme, set } = useTheme();
  return (
    <Card inset={false} style={{ padding: '4px 0' }}>
      <Setting
        first title={t('preferenTheme')}
        note={choice === 'system' ? t('preferenFollowingThisComputerS', { scheme: t(scheme === 'dark' ? 'themeDark' : 'themeLight') }) : t('preferenSetByHandThis')}
      >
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
    </Card>
  );
}

/* ── screen ───────────────────────────────────────────────────────────── */

/** `section` is which row of the column this page opens on. It is a prop and
 *  not only local state because five of the seven sections are otherwise
 *  reachable by pressing something, and a static render cannot press. Nothing
 *  passes it in the panel — the drawer opens this page on Accounts, which is
 *  the one that is usually the reason for coming. */
export function Preferences({ section: opening = 'accounts', onSection, only, now }: {
  /** The moment the page is drawn at, in seconds: when a sign-in ends is
   *  measured from it. */
  now?: number;
  section?: SectionId;
  /** These sections and nothing else, one under the other, with no side menu:
   *  how the tabs of the Machine place draw a section as a page of their own
   *  (Settings › General is Appearance and New chats; Accounts is Accounts). */
  only?: SectionId[];
  /** Given, the section is the panel's — in the address, so Back and a reload
   *  come back to it — and `section` is the one on screen. */
  onSection?: (section: SectionId) => void;
}) {
  const { hosts, order, focus } = useFleet();
  const [own, setOwn] = useState<SectionId>(opening);
  const section = onSection ? opening : own;
  const setSection = onSection ?? setOwn;
  const slot = focus ? hosts[focus] : null;
  const online = slot?.status === 'online';

  const [tools, setTools] = useState<ToolStatus[]>([]);
  const [npm, setNpm] = useState<boolean | null>(null);
  const [toolsLoading, setToolsLoading] = useState(false);
  const [toolsProblem, setToolsProblem] = useState<string | null>(null);

  // tool.status re-probes both CLIs, so it is asked for once per computer and
  // then only when the user asks again.
  const loadTools = useCallback(async () => {
    if (!focus || !online) return;
    setToolsLoading(true);
    setToolsProblem(null);
    try {
      const r: any = await toolStatus(focus);
      setTools(r?.tools ?? []);
      setNpm(typeof r?.npm === 'boolean' ? r.npm : null);
    } catch (e) {
      setToolsProblem(err(e));
    } finally {
      setToolsLoading(false);
    }
  }, [focus, online]);

  useEffect(() => { setTools([]); setNpm(null); }, [focus]);
  useEffect(() => { if (online) loadTools(); }, [loadTools]);

  const counts: Partial<Record<SectionId, number>> = {
    hosts: order.length,
    accounts: slot?.accounts.length,
    security: slot?.info?.roots?.length,
  };

  const items: PanelItem[] = SECTIONS.map((x) => ({
    key: x.id, label: x.label, icon: x.icon,
    count: counts[x.id] != null ? counts[x.id] : undefined,
  }));

  if (only) {
    const draw = (x: SectionId) => {
      if (x === 'appearance') {
        return (
          <Fragment key={x}>
            <Head title={t('preferenThisBrowser')} hint={t('preferenHowDivanLooksAnd')} />
            <AppearanceSection />
          </Fragment>
        );
      }
      if (x === 'hosts') return <HostsSection key={x} />;
      if (!slot || !focus) return null;
      if (x === 'defaults') return <DefaultsSection key={x} hostKey={focus} slot={slot} />;
      if (x === 'accounts') return <AccountsSection key={x} hostKey={focus} slot={slot} tools={tools} onTools={loadTools} now={now} />;
      // With About in front of them the other two are cards of that page.
      const whole = only.includes('about') && only.length > 1;
      if (x === 'tools') {
        return <ToolsSection key={x} tools={tools} npm={npm} loading={toolsLoading} problem={toolsProblem} onReload={loadTools} under={whole} />;
      }
      if (x === 'security') return <SecuritySection key={x} slot={slot} under={whole} />;
      if (x === 'about') return <AboutSection key={x} slot={slot} whole={whole} />;
      return null;
    };
    return (
      <>
        {only.some((x) => x !== 'appearance' && x !== 'hosts') && !slot && (
          <Aside>{t('preferenNoComputerPairedYet')}</Aside>
        )}
        {only.map(draw)}
      </>
    );
  }

  return (
    <div style={{
      flex: 1, minWidth: 0, display: 'flex', alignItems: 'stretch',
      overflow: 'hidden', background: T.bg,
    }}>
      {/* Web15's own column, the same part the drawer one level up is
          navigated by — this page is a drawer inside a drawer, and drawing it
          with a second kind of list would say it was something else. */}
      {/* As wide as the column itself and no wider: the sentence under the
          rows is what a `flex: none` box would otherwise be measured by, and
          one long line of it pushed this column to three hundred and eighty. */}
      <div style={{
        flex: 'none', width: SIZE.sidePanel, padding: '28px 12px 28px 20px', overflowY: 'auto',
      }}>
        <SidePanel
          title={t('shellThisComputer')}
          note={slot ? (slot.info?.name || slot.cfg.name) : t('preferenNothingIsPairedYet')}
          items={items} value={section} onChange={(k) => setSection(k as SectionId)}
        />
        <div style={{ fontSize: 12.5, lineHeight: 1.5, color: T.ink3, margin: '14px 12px 0' }}>
          {t('preferenEverySettingUnderThese')}
        </div>
      </div>

      <div style={{ flex: 1, minWidth: 0, overflowY: 'auto', padding: '28px 32px 40px 28px' }}>
        <div style={{
          display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0, maxWidth: 860,
        }}>
          {section === 'hosts' && <HostsSection />}

          {section === 'appearance' && (
            <>
              <Head
                title={t('preferenAppearance')}
                hint={t('preferenDivanIsDrawnIn')}
              />
              <AppearanceSection />
            </>
          )}

          {section !== 'hosts' && section !== 'appearance' && !slot && (
            <Aside>{t('preferenNoComputerPairedYet2')}</Aside>
          )}

          {section === 'accounts' && slot && focus && (
            <AccountsSection hostKey={focus} slot={slot} tools={tools} onTools={loadTools} />
          )}
          {section === 'defaults' && slot && focus && (
            <DefaultsSection hostKey={focus} slot={slot} />
          )}
          {section === 'tools' && slot && (
            <ToolsSection
              tools={tools} npm={npm} loading={toolsLoading}
              problem={toolsProblem} onReload={loadTools}
            />
          )}
          {section === 'security' && slot && <SecuritySection slot={slot} />}
          {section === 'about' && slot && <AboutSection slot={slot} />}
        </div>
      </div>
    </div>
  );
}
