/** The one Composer (HANDOVER §3, §5): the command bar and the New chat dialog,
 *  folded into a field. A send opens a chat and says the words in it; whether
 *  that is a question, a card or work to start is read from the sentence by
 *  the agent, not picked here.
 *
 *  Under the field, one row: four chips that say what a chat will open with
 *  (Project, Agent, Account, Model), and at its end the microphone and send. Every one of
 *  them has a default and none of them is a step — a menu opens only when its
 *  chip is pressed, a changed chip is drawn in ink with an × back to the
 *  default, and it applies to this one send. Typing `@name` sets the Project
 *  chip. The rules are `lib/compose.ts`.
 *
 *  Files are dropped on it, pasted into it or picked with the + beside the
 *  microphone, the way they are in a chat's own box. They are held here and go
 *  up with the send: the chat they belong to does not exist until then.
 */
import { beginDelivery, releaseDelivery, finishDelivery, sendsOnEnter, type SendFile } from '../lib/delivery';
import { appendAttachments, draftAttached, draftChoices, draftKey, draftText, useDrafts } from '../lib/drafts';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { DivanView } from '../lib/divan';
import { useFleet } from '../lib/fleet';
import { useAnswered } from '../lib/first-pass';
import { defaultAgent, defaultAgentLabel, hostDefaults, providerDefaults, usePrefs } from '../lib/prefs';
import { useThresholds } from '../lib/machine';
import { listAgents } from '../lib/actions';
import { appendSpeech } from '../lib/dictate';
import { toldDefaults, whereFor, type ToldPicks } from '../lib/tell';
import {
  accountOptions, defaultProject, limitsKey, lowQuota, mention, modelOptions, modelValue, readModel,
  type Picks,
} from '../lib/compose';
import type { Agent, Provider } from '../lib/protocol';
import { MicButton, useMic } from './Mic';
import { SendButton } from './SendButton';
import { VoiceGlow, WAVE_BAND, Waveform, waveMode } from './Voice';
import { ModelMenu } from './ModelGroups';
import { t } from '../lib/i18n';

const HIDDEN: React.CSSProperties = {
  position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0 0 0 0)',
  whiteSpace: 'nowrap',
};

const ARROW = <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>;
const CROSS = <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>;

export interface ComposerProps {
  view: DivanView;
  /** Open a chat with these words in it and go to it. */
  onAsk: (text: string, project: string | null, picks: ToldPicks, files: SendFile[], clientId: string) => Promise<unknown>;
  inputRef?: React.RefObject<HTMLTextAreaElement>;
  /** The product this Composer belongs to (the foot of a project page): every
   *  send carries it, and its Project chip cannot be changed. */
  lock?: string | null;
}

export function Composer({ view, onAsk, inputRef, lock = null }: ComposerProps) {
  const host = useFleet((s) => s.focus);
  const prefs = usePrefs((s) => s.defaults);
  const warn = useThresholds((s) => s.thresholds.warn);

  const key = draftKey(host ?? '', `compose:${lock ?? 'home'}`);
  const text = useDrafts((s) => draftText(s, key));
  const setText = (next: string | ((was: string) => string)) => useDrafts.getState().setText(key, next);
  const picks = useDrafts((s) => draftChoices(s, key)) as Picks;
  const choiceError = useDrafts((s) => s.choiceErrors[key]);
  const setPicks = (next: Picks | ((was: Picks) => Picks)) => useDrafts.getState().setChoices(key, next);
  const [menu, setMenu] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; error?: boolean } | null>(null);
  const [agents, setAgents] = useState<Agent[] | null>(null);
  const files = useDrafts((s) => draftAttached(s, key)) as SendFile[];
  const setFiles = (next: SendFile[] | ((was: SendFile[]) => SendFile[])) => useDrafts.getState().setAttached(key, next);
  const submitting = useRef(false);
  const [dragging, setDragging] = useState(false);
  // dragenter/dragleave also fire crossing between children, so the highlight
  // follows a depth count rather than the first leave it sees.
  const depth = useRef(0);
  const picker = useRef<HTMLInputElement>(null);
  const own = useRef<HTMLTextAreaElement>(null);
  const field = inputRef ?? own;
  const box = useRef<HTMLDivElement>(null);
  const mic = useMic({ hostKey: host, scopeKey: key, onCommit: (chunk) => setText((prev) => appendSpeech(prev, chunk)) });
  const shown = mic.interim ? appendSpeech(text, mic.interim) : text;
  const dictating = mic.here && mic.state !== 'idle';
  const wave = waveMode(dictating ? mic.state : 'idle');

  // The field is as tall as what is written in it; past the stylesheet's
  // max-height it scrolls instead.
  useLayoutEffect(() => {
    const el = field.current;
    if (!el) return;
    el.style.height = 'auto';
    if (el.scrollHeight) el.style.height = `${el.scrollHeight}px`;
  }, [shown, field, wave]);

  const home = defaultProject(view);
  const scoped = lock ?? (picks.project === undefined ? home : picks.project);
  const project = scoped ? view.projects.find((p) => p.key === scoped) ?? null : null;
  // The send goes to the computer the product is on (`whereFor`), which need
  // not be the one in focus, so every chip says what that computer would open
  // the chat with: its defaults, models, sign-ins, their limits and agents.
  const target = useFleet((s) => whereFor(project, s.hosts, s.focus).host);
  const to = useFleet((s) => (target ? s.hosts[target] ?? null : null));

  // What a chat opens with on that computer, before any chip is touched.
  const base = useMemo(() => (to && target
    ? toldDefaults(to, prefs, target) : null),
  [to, prefs, target]);
  const chosen = readModel(picks.model);
  const provider: Provider = chosen?.provider ?? base?.provider ?? 'claude';
  const pd = target ? providerDefaults(hostDefaults(prefs, target), provider) : null;
  const accounts = accountOptions(to?.accounts ?? [], provider);
  const account = picks.account ?? (provider === base?.provider ? base?.account_id : pd?.account_id) ?? '';
  const models = modelOptions(to?.catalog ?? null);
  const model = picks.model ?? (base?.model ? modelValue(base.provider, base.model) : undefined);

  // The sign-ins are a slow question and the Dashboard has not asked it yet:
  // read before the Model menu first opens, so its rows do not vanish under
  // the pointer when the answer lands.
  useEffect(() => {
    if (target && to?.status === 'online' && !to.accounts.length && !to.loading?.accounts) {
      useFleet.getState().refreshAccounts(target).catch(() => {});
    }
  }, [target, to?.status]);
  // Read again whenever the Model menu opens: a tool signed in since the
  // list was read (on another device, or in a terminal) is offered when the
  // answer lands, and the menu already drawn stays until then.
  useEffect(() => {
    if (menu === 'model' && target && to?.status === 'online') {
      useFleet.getState().refreshAccounts(target).catch(() => {});
    }
  }, [menu, target, to?.status]);

  // Which agents exist depends on the sign-in: asked once per computer and account.
  useEffect(() => {
    if (!target || to?.status !== 'online') { setAgents(null); return; }
    let alive = true;
    setAgents(null);
    listAgents(target, account || null, undefined, provider)
      .then((r: any) => { if (alive) setAgents((r?.agents ?? []).filter((a: Agent) => a.installed)); })
      .catch(() => { if (alive) setAgents([]); });
    return () => { alive = false; };
  }, [target, account, provider, to?.status]);

  // A menu closes on a press anywhere else, and on Escape.
  useEffect(() => {
    if (!menu) return;
    const away = (e: MouseEvent) => {
      if (!(e.target as HTMLElement | null)?.closest?.('[data-menu-root]')) setMenu(null);
    };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setMenu(null); };
    document.addEventListener('mousedown', away);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', esc); };
  }, [menu]);

  // The agent a chat opens with when the chip is left alone: the one chosen
  // in Settings › New chat defaults, Hermes where none was.
  const usual = target ? hostDefaults(prefs, target).lastAgent : undefined;
  const hermes = defaultAgent(agents ?? [], usual);
  const agentLabel = picks.agent === undefined
    ? defaultAgentLabel(agents, usual)
    : picks.agent === null ? t('prefsNoAgent')
      : (agents?.find((a) => a.id === picks.agent)?.label ?? picks.agent);
  const low = lowQuota(to?.limits?.[limitsKey(provider, account)], warn) === true;

  const change = (value: string) => {
    if (lock) { setText(value); if (said?.error) setSaid(null); return; }
    const m = mention(view, value);
    if (m.project && !setPicks((p) => ({ ...p, project: m.project }))) return;
    setText(m.text);
    if (said?.error) setSaid(null);
  };

  const addFiles = (list: FileList) => {
    setFiles((was) => appendAttachments(was, Array.from(list)));
    if (said?.error) setSaid(null);
  };

  // A screenshot on the clipboard is a file, not text. A rich copy carries
  // both, and there the text is what was meant.
  const onPaste = (e: React.ClipboardEvent) => {
    const pasted = e.clipboardData?.files;
    if (!pasted?.length || e.clipboardData.getData('text/plain').trim()) return;
    e.preventDefault();
    addFiles(pasted);
  };

  const send = async () => {
    if (choiceError) return;
    if (dictating) { mic.stop(); return; }
    const m = lock ? { project: null, text } : mention(view, text, true);
    const scope = lock ?? m.project ?? (picks.project === undefined ? home : picks.project);
    const words = m.text.trim();
    if (m.project) {
      if (!setPicks((p) => ({ ...p, project: m.project }))) return;
      setText(m.text);
    }
    const sentPicks = draftChoices(useDrafts.getState(), key) as Picks;
    if ((!words && !files.length) || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setSaid(null);
    let clientId: string | undefined;
    try {
      const selected = scope ? view.projects.find((p) => p.key === scope) : null;
      const fleet = useFleet.getState();
      clientId = beginDelivery(key, m.text, files, {
        picks: sentPicks, target: whereFor(selected, fleet.hosts, host),
      });
      const m2 = readModel(sentPicks.model);
      await onAsk(words, scope, {
        ...(m2 ? { provider: m2.provider, model: m2.model } : {}),
        ...(sentPicks.account !== undefined ? { account_id: sentPicks.account } : {}),
        ...(sentPicks.agent !== undefined ? { agent: sentPicks.agent } : {}),
      }, files, clientId);
      if (draftChoices(useDrafts.getState(), key) === sentPicks) useDrafts.getState().acknowledge(key, m.text, files);
      finishDelivery(clientId);
      // A changed chip was for that one send.
      if (draftChoices(useDrafts.getState(), key) === sentPicks) setPicks({});
    } catch (e: any) {
      setSaid({ text: e?.message ?? t('chatPaneThatDidNotReach'), error: true });
    } finally {
      if (clientId) releaseDelivery(clientId);
      submitting.current = false;
      setBusy(false);
    }
  };

  // The chips say what a chat would open with, which is not known until this
  // computer has said what it offers — models, sign-ins and their limits, the
  // agents those have — and the boards which product is the usual one. Drawn
  // as each came in, they grew and slid along the row; now they are drawn
  // once, in the row's own room, and the buttons at its end never move.
  const offered = useAnswered(['info', 'accounts', 'limits'], [target], agents !== null || to?.status !== 'online');
  const boards = useAnswered(['board']);
  const pick = (patch: Picks) => { setPicks((p) => ({ ...p, ...patch })); setMenu(null); };
  const reset = (key: keyof Picks) => setPicks((p) => { const next = { ...p }; delete next[key]; return next; });

  const projectOptions = view.projects.map((p) => ({ value: p.key, label: p.name }));
  const agentOptions = [
    ...(agents ?? []).map((a) => ({ value: a.id, label: a.label || a.name })),
    { value: '', label: t('prefsNoAgent') },
  ];
  const modelLabel = models.find((o) => o.value === model)?.label ?? (model ? readModel(model)?.model : null) ?? t('composerNoneOffered');
  const accountLabel = accounts.find((o) => o.value === account)?.label
    ?? (account ? account : t('useDefaultAccount'));

  return (
    <section className="dv-glass-strong dv-composer" ref={box} aria-label={t('composerComposer')}
      // Isolated so the glow sits on the box's surface under its content;
      // raised so the pickers' menus still open over what follows the box.
      style={{ position: 'relative', isolation: 'isolate', zIndex: 1 }}
      data-dragging={dragging ? 'true' : undefined}
      onDragEnter={(e) => {
        if (!e.dataTransfer?.types.includes('Files')) return;
        depth.current += 1;
        setDragging(true);
      }}
      onDragOver={(e) => { if (e.dataTransfer?.types.includes('Files')) e.preventDefault(); }}
      onDragLeave={() => { depth.current = Math.max(0, depth.current - 1); if (!depth.current) setDragging(false); }}
      onDrop={(e) => {
        if (!e.dataTransfer?.types.includes('Files')) return;
        e.preventDefault();
        depth.current = 0;
        setDragging(false);
        if (e.dataTransfer.files.length) addFiles(e.dataTransfer.files);
      }}>
      {files.length > 0 && (
        <ul className="dv-attached" aria-label={t('composerAttachedFiles')}>
          {files.map((f, i) => (
            <li key={`${f.name}-${f.lastModified}-${i}`}>
              {!('missingFile' in f) && f.type.startsWith('image/') ? <Thumb file={f} /> : <span className="name">{f.name}</span>}
              <button type="button" className="dv-icon-btn dv-hit" aria-label={t('composerRemove', { name: f.name })}
                onClick={() => setFiles((was) => was.filter((_, at) => at !== i))}>{CROSS}</button>
            </li>
          ))}
        </ul>
      )}
      <label htmlFor="composer-in" style={HIDDEN}>{t('composerMessageToDivan')}</label>
      <textarea
        id="composer-in" ref={field} rows={2}
        placeholder={mic.state === 'listening' ? t('micListening')
          : lock ? t('composerTellDivanWhatTo', { v1: project?.name ?? lock }) : t('composerTellDivanWhatTo2')}
        value={shown} readOnly={mic.locked}
        style={wave === 'off' ? undefined : { paddingBottom: 2 + WAVE_BAND }}
        onChange={(e) => change(e.target.value)}
        onPaste={onPaste}
        onKeyDown={(e) => {
          if (sendsOnEnter(e.nativeEvent)) { e.preventDefault(); void send(); }
        }}
      />
      <Waveform field={field} mode={wave} />
      <div className="dv-composer-foot">
        <div className="dv-pickers" role="group" aria-label={t('composerWhatANewChat')}
          aria-busy={!(offered && boards) || undefined}>
          {offered && boards && (<>
          {lock ? (
            <span className="dv-chip dv-picker" data-picker="Project" data-locked="true"
              aria-label={t('composerProjectFixedToThis', { v1: project?.name ?? lock })}>
              <span className="lbl">{t('workProject')}</span>
              <span className="val">{project?.name ?? lock}</span>
            </span>
          ) : (
            <Picker name="Project" label={t('pickProject')} value={project ? project.name : t('wordAuto')}
              changed={picks.project !== undefined && picks.project !== home}
              open={menu === 'project'} onOpen={() => setMenu(menu === 'project' ? null : 'project')}
              onReset={() => reset('project')}>
              <Menu label={t('shellProjects')} options={[{ value: '', label: t('wordAuto') }, ...projectOptions]}
                value={scoped ?? ''} empty={t('composerNoProjectOnAny')}
                onPick={(v) => pick({ project: v || null })} />
            </Picker>
          )}
          <Picker name="Agent" label={t('pickAgent')} value={agentLabel} changed={picks.agent !== undefined}
            open={menu === 'agent'} onOpen={() => setMenu(menu === 'agent' ? null : 'agent')}
            onReset={() => reset('agent')}>
            <Menu label={t('agentsTab')} options={agentOptions}
              value={picks.agent === undefined ? (hermes?.id ?? '') : (picks.agent ?? '')}
              empty={agents === null ? t('draftHeaReadingTheAgents') : t('draftHeaNoAgentInstalled')}
              onPick={(v) => pick({ agent: v || null })} />
          </Picker>
          <Picker name="Account" label={t('pickAccount')} value={accountLabel} changed={picks.account !== undefined}
            open={menu === 'account'} onOpen={() => setMenu(menu === 'account' ? null : 'account')}
            onReset={() => reset('account')}
            warn={low ? t('composerLowQuota') : null}>
            <Menu label={t('accounts')} options={accounts} value={account}
              empty={t('draftHeaNoSignInReported')} onPick={(v) => pick({ account: v })} />
          </Picker>
          <Picker name="Model" label={t('pickModel')} value={modelLabel} changed={picks.model !== undefined}
            open={menu === 'model'} onOpen={() => setMenu(menu === 'model' ? null : 'model')}
            onReset={() => reset('model')}>
            <ModelMenu catalog={to?.catalog} accounts={to?.accounts} value={model} empty={t('draftHeaThisComputerHasNot')}
              onPick={(v) => pick({ model: v })} />
          </Picker>
          </>)}
        </div>
        <div className="dv-composer-acts">
          <span className="dv-meta" title={t('composerSearchChatsFoldersAnd')}>⌘K</span>
          <input ref={picker} type="file" multiple name="attachments" style={{ display: 'none' }}
            onChange={(e) => { if (e.target.files?.length) addFiles(e.target.files); e.target.value = ''; }} />
          <button type="button" className="dv-icon-btn dv-attach dv-hit" aria-label={t('chatCompAttachAFile')} title={t('chatCompAttachAFile')}
            onClick={() => picker.current?.click()}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
          </button>
          <MicButton mic={mic} size={36} quiet />
          <SendButton size={38} glyph={18} label={t('divanSend')}
            mode={busy ? 'sending' : text.trim() || files.length ? 'send' : 'idle'}
            disabled={busy || !!choiceError || (!text.trim() && !files.length)}
            onClick={() => void send()} />
        </div>
      </div>
      {(busy || !!said || !!mic.error || !!choiceError) && (
        <p className="dv-meta" role="status" style={{ margin: '10px 4px 0', color: said?.error || mic.error || choiceError ? 'var(--red)' : undefined }}>
          {busy ? t('composerStartingAChat') : choiceError ?? mic.error ?? said?.text}
        </p>
      )}
      <VoiceGlow on={wave === 'live'} radius={28} scale={1.4} />
    </section>
  );
}

/** A picture waiting to be sent, drawn from the file itself: nothing has been
 *  uploaded yet, so there is no address on the computer to show it from. */
function Thumb({ file }: { file: File }) {
  const [src, setSrc] = useState('');
  useEffect(() => {
    const url = URL.createObjectURL(file);
    setSrc(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);
  return src ? <img src={src} alt={file.name} /> : null;
}

/** One of the four: `Agent Hermes ⌄`, quiet while it is the default, in ink with
 *  an × once it is not. */
function Picker({ name, label = name, value, changed, open, onOpen, onReset, warn, children }: {
  /** The chip's handle for the code (`data-picker`); `label` is what it shows. */
  name: string; label?: string; value: string; changed: boolean; open: boolean;
  onOpen: () => void; onReset: () => void; warn?: string | null; children: React.ReactNode;
}) {
  return (
    <span data-menu-root="" data-picker={name} style={{ position: 'relative', display: 'inline-flex', alignItems: 'center' }}>
      <button type="button" className="dv-chip dv-picker dv-hit" aria-haspopup="menu" aria-expanded={open}
        data-changed={changed ? 'true' : undefined} onClick={onOpen}
        aria-label={`${label}: ${value}${warn ? `, ${warn}` : ''}`}>
        <span className="lbl">{label}</span>
        <span className="val">{value}</span>
        {!!warn && <><i className="dv-dot dv-dot--ask" aria-hidden="true" /><span className="warn">{warn}</span></>}
        {ARROW}
      </button>
      {changed && (
        <button type="button" className="dv-icon-btn dv-picker-x dv-hit" aria-label={t('composerBackToTheDefault', { name: label })}
          onClick={onReset}>{CROSS}</button>
      )}
      {open && children}
    </span>
  );
}

/** The menu under a chip: `--glass-2`, `--radius-md`, one radio per option. */
function Menu({ label, options, value, onPick, empty }: {
  label: string; options: { value: string; label: string; note?: string }[];
  value: string | null; onPick: (value: string) => void; empty: string;
}) {
  return (
    <div role="menu" aria-label={label} className="dv-menu">
      {options.length ? options.map((o) => (
        <button key={o.value || '-'} type="button" role="menuitemradio" aria-checked={o.value === value}
          onClick={() => onPick(o.value)}>
          <span>{o.label}</span>
          {!!o.note && <span className="dv-meta">{o.note}</span>}
        </button>
      )) : <p className="dv-meta" style={{ margin: 0, padding: '8px 10px' }}>{empty}</p>}
    </div>
  );
}
