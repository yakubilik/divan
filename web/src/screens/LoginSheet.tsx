/** Sign-in modal for CLI accounts in Settings. */
import { useCallback, useEffect, useReducer, useRef, useState, type ReactNode } from 'react';
import { T } from '../lib/theme';
import { P, Spinner, mono } from '../ui/kit';
import { Button, Card, Cell, Note, Quoted, Well } from '../ui/divan';
import { Modal, ModalHead } from '../components/Modal';
import { HandoverView } from '../components/Handover';
import { onAnyEvent, useFleet } from '../lib/fleet';
import { errText, t } from '../lib/i18n';
import { until } from '../lib/format';
import { copyText } from '../lib/clipboard';
import { TOOL_NAMES, type CliAccount, type LoginMethod, type LoginPrompt, type Provider } from '../lib/protocol';
import { START, inFlight, looksLikeEmailCode, sameSignIn, step } from '../lib/signin';
import { accountName, err, Field, Pick, Quiet } from './PrefsParts';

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
function StepHead({ n, children }: { n?: number; children: ReactNode }) {
  return (
    <div style={{ display: 'flex', alignItems: 'baseline', gap: 9, fontSize: 14, fontWeight: 600 }}>
      {n != null && <span style={{ ...mono, fontSize: 12, color: T.ink3 }}>{n}</span>}
      <span>{children}</span>
    </div>
  );
}

/** The middle of the sheet while there is nothing for a person to do but wait:
 *  one moving thing, and the sentence saying what it is waiting for. */
function Waiting({ children, note }: { children: ReactNode; note?: ReactNode }) {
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

