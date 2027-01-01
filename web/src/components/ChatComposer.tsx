/** The box a person types in, and everything that goes with it.
 *
 *  It was inside the chat screen, which is where it is mostly used and where
 *  it was written. It is out here because it is used in two places now: the
 *  chat screen, and the window a chat opens in on the Dashboard
 *  (`ChatPanel.tsx`). Those two had *different* boxes for a while — the window
 *  had the design system's one-line field, with no send button, no attachments
 *  and no way to stop a turn — and a chat that can do less depending on which
 *  window it is in is two chats.
 *
 *  So: one composer. `compact` is the only thing the window asks for, and it
 *  is a size rather than a feature — the same buttons, the same keys, the same
 *  drag-and-drop, drawn for 350 pt instead of 900.
 *
 *  The microphone is the panel's own, not the phone's. A voice note is a file
 *  the agent is handed; this is dictation — the words go in the box, you read
 *  them, and you press send yourself. `lib/dictate.ts` is the engine and the
 *  reasoning; what is here is the button, the counter and where the live words
 *  land.
 *
 *  It is also the box of a chat that does not exist yet: the Chat place's New
 *  chat (`chat` null). Nothing is made on the computer by typing or attaching
 *  there — an upload needs a chat to be filed under — so what is attached is
 *  held in the browser (`held`) and handed to `onSend` as it is, and the
 *  caller opens the chat, uploads the files to it and sends, in that order.
 */
import { useEffect, useRef, useState } from 'react';
import { useClearOfCorner } from '../lib/corner';
import { appendAttachments, draftAttached, draftChoices, draftKey, draftText, missingAttachment, useDrafts } from '../lib/drafts';
import { beginDelivery, releaseDelivery, delivery, saveDelivery, finishDelivery, newDeliveryId, requireFile, sendsOnEnter } from '../lib/delivery';
import { t, sendError } from '../lib/i18n';
import { C, R } from '../lib/theme';
import { Icon, P, Spinner, mono } from '../ui/kit';
import { fileUrl } from '../lib/actions';
import { appendSpeech, dictateLang, langName } from '../lib/dictate';
import { MicButton, useMic } from './Mic';
import { PlusMenu } from './PlusMenu';
import { SecretModal } from './SecretModal';
import { SendButton } from './SendButton';
import { VoiceGlow, WAVE_BAND, Waveform, waveMode } from './Voice';
import { formatSecretMessage, matchSecretPrefix, parseSecretCommand, secretCommandLabel, secretCommands } from '../lib/secret-input';
import type { Chat } from '../lib/protocol';

/** A file attached to a box whose chat does not exist yet: the file itself, kept
 *  in the browser until the send opens the chat it goes up to. `path` is only
 *  an id here, for the tray to remove it by. */
export interface Held { path: string; name: string; size: number; kind: string; file: File }

/** What the daemon will call it, guessed from the browser's type: a picture
 *  gets a thumbnail in the tray, a recording the microphone chip. */
export function held(file: File): Held {
  const type = file.type || '';
  const kind = type.startsWith('image/') ? 'image' : type.startsWith('audio/') ? 'audio' : 'file';
  return { path: `held:${newDeliveryId()}:${file.name}`, name: file.name, size: file.size, kind, file };
}

function Preview({ file, src, style }: { file?: File; src: string; style: React.CSSProperties }) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    if (!file) return;
    const next = URL.createObjectURL(file);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [file]);
  return <img src={file ? url || undefined : src} alt="" style={style} />;
}

export function Tray({ items, hostKey, busy, onRemove }: {
  items: any[]; hostKey: string; busy: boolean; onRemove: (path: string) => void;
}) {
  const src = (a: any) => {
    if (a.file || a.missingFile) return ''; // held: nothing to preview on the computer yet
    try { return fileUrl(hostKey, a.view || a.path); } catch { return ''; }
  };
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center', marginBottom: 8 }}>
      {items.map((a) => (
        <div key={a.path} style={{ position: 'relative' }}>
          {a.kind === 'image' && (a.file || src(a)) ? (
            <Preview
              file={a.file} src={src(a)}
              style={{
                width: 56, height: 56, objectFit: 'cover', display: 'block',
                borderRadius: R.btn, border: `1px solid ${C.border}`, background: C.bg,
              }}
            />
          ) : (
            <div style={{
              display: 'flex', alignItems: 'center', gap: 6, height: 32, padding: '0 10px',
              borderRadius: R.btn, background: C.surface2, border: `1px solid ${C.border}`,
              maxWidth: 200,
            }}>
              <Icon path={a.kind === 'audio' ? P.mic : P.copy} size={13} color={C.mute} />
              <span style={{
                ...mono, fontSize: 12, color: C.text2, minWidth: 0,
                whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
              }}>{a.name}</span>
            </div>
          )}
          <button
            type="button" onClick={() => onRemove(a.path)} title={t('remove')}
            style={{
              position: 'absolute', top: -6, right: -6, width: 18, height: 18, borderRadius: 9,
              display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer',
              background: C.surface, border: `1px solid ${C.border}`, padding: 0,
            }}
          >
            <Icon path={P.x} size={10} color={C.text2} />
          </button>
        </div>
      ))}
      {busy && <Spinner size={14} />}
    </div>
  );
}

/** Seconds as `0:07`. A dictation is never long enough to need an hour in it. */
const clock = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;

/** The draft of the chat that has not been opened yet, per computer. */
export const FRESH = 'new';

export function ChatComposer({ chat, hostKey, busy, sending, compact,
                               onSend, onInterrupt, onUpload, placeholder, autoFocus, fieldRef, intent, controls }: {
  /** Null for New chat: the box before there is a chat (see the top). */
  chat: Chat | null; hostKey: string; busy: boolean; sending: boolean;
  /** Drawn for a 350 pt window: the same parts, one size down, and the line of
   *  keyboard hints dropped — there is no room for it and nobody reads it
   *  twice. */
  compact?: boolean;
  /** The chat's settings, drawn at the right of the line under the box. Where
   *  they are given, the keyboard hints give that line up to them; what a
   *  dictation says while it runs still has its place at the left. Not drawn
   *  in the compact box. */
  controls?: React.ReactNode;
  /** New-chat choices are part of the retry identity; existing chats use their key. */
  intent?: Record<string, any>;
  /** Resolves only after the computer acknowledges the send. */
  onSend: (text: string, attachments: any[], clientId: string) => Promise<unknown>;
  /** Stops the turn; a rejection is said under the box, since the agent goes
   *  on working when the stop did not reach the computer. */
  onInterrupt: () => unknown;
  onUpload?: (file: File) => Promise<any>;
  placeholder?: string;
  autoFocus?: boolean;
  fieldRef?: React.Ref<HTMLTextAreaElement>;
}) {
  // What is typed and what is attached belong to the chat, not to this box:
  // the box stays mounted while the chat under it changes (`lib/drafts.ts`).
  const key = draftKey(hostKey, chat?.id ?? FRESH);
  const text = useDrafts((s) => draftText(s, key));
  const pending = useDrafts((s) => draftAttached(s, key));
  const setText = (next: string | ((was: string) => string)) =>
    useDrafts.getState().setText(key, next);
  const setPending = (next: any[] | ((was: any[]) => any[])) =>
    useDrafts.getState().setAttached(key, next);
  // Uploads on their way, counted by the draft they belong to: two files added
  // one after the other are two uploads, and the first to finish does not mean
  // the other has; the box stays mounted while the chat under it changes, and
  // one chat's upload is not another's.
  const [uploads, setUploads] = useState<Record<string, number>>({});
  const uploading = (uploads[key] ?? 0) > 0;
  const counted = (k: string, by: number) => setUploads((was) => {
    const n = (was[k] ?? 0) + by;
    const next = { ...was };
    if (n > 0) next[k] = n; else delete next[k];
    return next;
  });
  const [failure, setFailure] = useState<{ key: string; message: string } | null>(null);
  const choiceError = useDrafts((s) => s.choiceErrors[key]);
  const error = choiceError ?? (failure?.key === key ? failure.message : null);
  const setError = (message: string | null) => setFailure(message ? { key, message } : null);
  const [dragging, setDragging] = useState(false);
  const [starting, setStarting] = useState(false);
  const [secretBox, setSecretBox] = useState<{ label: string; fromSlash: boolean } | null>(null);
  const submitting = useRef(false);
  const latestIntent = useRef(intent);
  latestIntent.current = intent;
  const ref = useRef<HTMLTextAreaElement | null>(null);
  const setRef = (el: HTMLTextAreaElement | null) => {
    ref.current = el;
    if (typeof fieldRef === 'function') fieldRef(el);
    else if (fieldRef) (fieldRef as React.MutableRefObject<HTMLTextAreaElement | null>).current = el;
  };
  const file = useRef<HTMLInputElement>(null);
  // The windows in the corner stand over the page: the box comes in from the
  // right rather than have the send disc drawn under one of them.
  const outer = useRef<HTMLDivElement>(null);
  const clear = useClearOfCorner(outer);
  const photo = useRef<HTMLInputElement>(null);

  const mic = useMic({
    hostKey, scopeKey: key, folder: chat?.cwd.split(/[/\\]/).pop(),
    onCommit: (chunk) => setText((prev) => appendSpeech(prev, chunk)),
  });
  const listening = mic.state === 'listening';
  // The words the engine has not committed yet are shown where they are going
  // to land rather than beside it, so there is one place to read. While they
  // are drawn the box is the dictation's (`locked`): `onChange` would write
  // them into the draft, and their phrase would then add them a second time.
  const shown = mic.interim ? appendSpeech(text, mic.interim) : text;
  const dictating = mic.here && mic.state !== 'idle';
  const wave = waveMode(dictating ? mic.state : 'idle');

  // Dictation appends, so the end of the box is the part worth looking at.
  useEffect(() => {
    if (!listening) return;
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [listening, shown]);
  // dragenter/dragleave also fire crossing between children, so the highlight
  // follows a depth count rather than the first leave it sees.
  const depth = useRef(0);

  // Attaching is an upload now and a send later, so the pictures can be looked
  // at — and a caption typed — before the agent is handed them.
  const addFiles = async (files: FileList) => {
    const additions = Array.from(files).map(held);
    // Recovered files keep their metadata signature until submit. Eagerly
    // replacing one with an upload reference would lose its pending send id.
    const immediate = additions.filter((a) => missingAttachment(pending, a) < 0);
    setPending((p) => appendAttachments(p, additions));
    if (!chat || !onUpload) return;
    if (!immediate.length) { setError(null); return; }
    // The draft these files were added to, whatever the box shows by the time
    // they are up.
    const into = key;
    counted(into, 1);
    setError(null);
    try {
      for (const a of immediate) {
        const uploaded = await onUpload(a.file);
        useDrafts.getState().setAttached(into, (p) => p.map((item) => item === a ? uploaded : item));
      }
    } catch (e: any) { setError(e?.message ?? t('uploadFailed')); }
    finally { counted(into, -1); }
  };

  // A screenshot on the clipboard is a file, not text — nothing lands in the
  // textarea on its own. Rich copies (a spreadsheet cell, a styled snippet)
  // carry both a rendering and the text that was actually meant, so only a
  // paste with no text of its own becomes an upload.
  const onPaste = (e: React.ClipboardEvent) => {
    const files = e.clipboardData?.files;
    if (!files?.length) return;
    if (e.clipboardData.getData('text/plain').trim()) return;
    e.preventDefault();
    addFiles(files);
  };

  // Cleared after every pick, so the same file chosen twice is still a change.
  const picked = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files?.length) addFiles(e.target.files);
    e.target.value = '';
  };

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    depth.current = 0;
    setDragging(false);
    if (e.dataTransfer?.files?.length) addFiles(e.dataTransfer.files);
  };

  /** The two discs at either end of the box. The frames draw them at 36; a
   *  window 350 wide has room for 30 and not for 36. */
  const disc = compact ? 30 : 36;
  /** One line of the field and its padding are exactly as tall as a disc, so a
   *  single line of text sits on the discs' centre; a field taller than that
   *  leaves the line at the top of the gap. On the phone layout a disc is a
   *  44 px press, which `divan-app.css` says in `--dv-press`. */
  const line = compact ? 19 : 22;
  const press = `var(--dv-press, ${disc}px)`;
  const tallest = compact ? 120 : 200;

  // Grow with the text, up to a point. Measured from 0 rather than 'auto' so a
  // second pass cannot read back the height the first pass just set.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = '0px';
    el.style.height = `${Math.max(disc, Math.min(tallest, el.scrollHeight))}px`;
  }, [shown, disc, tallest, wave]);

  const stop = () => {
    setError(null);
    Promise.resolve(onInterrupt()).catch((e: any) => setError(sendError(e)));
  };

  const secretCmds = secretCommands(t('secretSlashAliases'));
  const showSecretSlash = !dictating && matchSecretPrefix(text, secretCmds);
  const openSecret = (label = '', fromSlash = false) => {
    if (fromSlash) setText('');
    setSecretBox({ label, fromSlash });
  };

  const deliver = async (body: string, clearText: string) => {
    submitting.current = true;
    setStarting(true); setError(null);
    let clientId: string | undefined;
    try {
      clientId = beginDelivery(key, body, pending, intent === undefined ? undefined : { picks: intent, target: { host: hostKey } });
      const attached = chat ? [...(delivery(clientId)?.uploaded ?? [])] : [];
      for (const a of pending.slice(attached.length)) {
        if (chat && (a.file || a.missingFile)) {
          const file = requireFile(a.file ?? a);
          if (!onUpload) throw new Error(t('uploadFailed'));
          attached.push(await onUpload(file));
        } else attached.push(a);
        if (chat) saveDelivery(clientId, { uploaded: [...attached] });
      }
      const caption = !chat ? body : body
        || attached.map((a) => a.transcript).filter(Boolean).join('\n')
        || t('lookAtFile');
      await onSend(caption, attached, clientId);
      if (latestIntent.current === intent) {
        useDrafts.getState().acknowledge(key, clearText, pending);
        if (!chat && draftChoices(useDrafts.getState(), key) === intent) {
          useDrafts.getState().setChoices(key, {});
        }
      }
      finishDelivery(clientId);
    } finally {
      if (clientId) releaseDelivery(clientId);
      submitting.current = false; setStarting(false);
    }
  };

  const submit = async () => {
    if (submitting.current || sending || uploading || choiceError) return;
    if (dictating) { mic.stop(); return; }
    const words = text.trim();
    if (!words && !pending.length) return;
    const slash = parseSecretCommand(words, secretCmds);
    if (slash) { openSecret(slash.label, true); return; }
    try {
      await deliver(words, text);
    } catch (e: any) { setError(e?.message || sendError(e)); }
  };

  const sendSecret = async (placeholder: string, label: string) => {
    if (submitting.current || sending || uploading || choiceError) throw new Error(t('secretModalFailed'));
    const draft = secretBox?.fromSlash ? '' : text;
    const body = formatSecretMessage(placeholder, label, draft);
    await deliver(body, draft);
  };

  const folder = chat?.cwd.split(/[/\\]/).pop();
  const ready = !!text.trim() || pending.length > 0;
  // The disc lights up (`SendButton`: dark, with its metal ring) only when
  // pressing it would do something: send, end a dictation, or stop the turn,
  // which it says with a square. At rest it is the quiet fill.
  const armed = busy || ready || sending || starting || dictating;
  // While a dictation runs the disc ends it (`submit`), busy or not: the
  // microphone beside it shows a stop square then too, and a second square
  // that stopped the agent instead would be pressed by mistake.
  const stops = busy && !ready && !dictating;
  return (
    <div
      ref={outer}
      style={{
        padding: compact ? '6px 10px 10px' : '8px 20px 16px', flexShrink: 0,
        ...(clear > (compact ? 10 : 20) ? { paddingRight: clear } : null),
      }}
      onDragEnter={(e) => {
        if (!e.dataTransfer?.types.includes('Files')) return;
        depth.current += 1;
        setDragging(true);
      }}
      onDragOver={(e) => { if (e.dataTransfer?.types.includes('Files')) e.preventDefault(); }}
      onDragLeave={() => { depth.current = Math.max(0, depth.current - 1); if (!depth.current) setDragging(false); }}
      onDrop={onDrop}
    >
      {(pending.length > 0 || uploading) && (
        <Tray
          items={pending} hostKey={hostKey} busy={uploading}
          onRemove={(p) => setPending((list) => list.filter((a) => a.path !== p))}
        />
      )}
      {(error || mic.error) && (
        <div style={{ fontSize: 12, color: C.danger, marginBottom: 6 }}>{error || mic.error}</div>
      )}
      {showSecretSlash && (
        <div style={{ marginBottom: 6 }}>
          <button
            type="button"
            data-secret-slash=""
            onClick={() => openSecret(secretCommandLabel(text, secretCmds), true)}
            style={{
              display: 'inline-flex', alignItems: 'center', gap: 8, padding: '6px 12px',
              borderRadius: R.btn, background: C.surface2, border: `1px solid ${C.border}`,
              color: C.text, fontSize: 13, cursor: 'pointer',
            }}
          >
            <Icon path={P.key} size={14} color={C.mute} />
            <span style={{ ...mono, fontWeight: 600 }}>{t('secretSlash')}</span>
            <span style={{ color: C.text2 }}>{t('secretSlashHint')}</span>
          </button>
        </div>
      )}
      {mic.state === 'installing' && (
        <div style={{ fontSize: 12, color: C.text2, marginBottom: 6, display: 'flex', alignItems: 'center', gap: 6 }}>
          <Spinner size={12} />
          {t('micFetchingTheSpeechModel', { langName: langName(dictateLang()) })}
        </div>
      )}
      {/* The chat's own box is the Composer of the frame (HANDOVER §4.8); the
          small one in a question window keeps its pill. */}
      <div className={compact ? undefined : 'dv-glass-strong dv-composer'} style={{
        display: 'flex', alignItems: 'flex-end', gap: 8, position: 'relative', isolation: 'isolate',
        ...(compact
          ? { padding: 6, borderRadius: R.composer, background: C.surface, border: `1px solid ${dragging ? C.accent : C.border}` }
          : { padding: '10px 10px 10px 12px', ...(dragging ? { borderColor: C.accent } : null) }),
      }}>
        {/* Two pickers, one way in: Photo only narrows what the dialog
            offers, and whatever either hands over is added the same way. */}
        <input
          ref={file} type="file" multiple name="attachments" style={{ display: 'none' }}
          onChange={picked}
        />
        <input
          ref={photo} type="file" multiple accept="image/*" name="photos" style={{ display: 'none' }}
          onChange={picked}
        />
        <PlusMenu
          press={press} glyph={compact ? 15 : 18}
          onAttach={() => file.current?.click()} onPhoto={() => photo.current?.click()}
          onSecret={() => openSecret('', false)}
        />
        <textarea
          ref={setRef} name="composer" aria-label={t('message')} value={shown} rows={1} autoFocus={autoFocus}
          readOnly={mic.locked}
          onChange={(e) => setText(e.target.value)}
          onPaste={onPaste}
          onKeyDown={(e) => {
            if (sendsOnEnter(e.nativeEvent)) { e.preventDefault(); void submit(); return; }
            // ⌥Space, which in a text field types a space nothing can break a
            // line at — so there is nothing to lose by taking it, and it is
            // the one chord neither the browser nor the panel already has.
            if (e.code === 'Space' && e.altKey && !e.metaKey && !e.ctrlKey) {
              e.preventDefault();
              mic.state === 'idle' ? mic.start() : mic.stop();
            }
          }}
          placeholder={listening ? t('micListening')
            : busy ? t('chatCompYouCanAlreadyType') : placeholder ?? t('chatCompMessage', { folder })}
          style={{
            flex: 1, minWidth: 0, alignSelf: 'center', boxSizing: 'border-box', minHeight: press, maxHeight: tallest, resize: 'none',
            background: 'transparent', border: 'none', outline: 'none',
            fontSize: compact ? 13.5 : 15, lineHeight: `${line}px`,
            padding: `calc((${press} - ${line}px) / 2) ${compact ? 4 : 6}px`, color: C.text, overflowY: 'auto',
            ...(wave === 'off' ? null : { paddingBottom: `calc((${press} - ${line}px) / 2 + ${WAVE_BAND}px)` }),
          }}
        />
        <Waveform field={ref} mode={wave} />
        <MicButton mic={mic} size={disc} quiet />
        <SendButton
          size={disc} glyph={compact ? 14 : 16}
          mode={sending || starting ? 'sending' : stops ? 'stop' : armed ? 'send' : 'idle'}
          onClick={stops ? stop : submit}
          disabled={starting || uploading || sending || !!choiceError || (!busy && !ready && !dictating)}
          label={stops ? t('chatCompStop') : t('divanSend')}
        />
        <VoiceGlow on={wave === 'live'} radius={28} small={compact} />
      </div>
      {!compact && (
        // One line under the box: what a dictation says at the left, the
        // chat's settings at the right. Too narrow for both, it wraps — the
        // settings stay at the right of their own line — and never runs out
        // past the box.
        <div data-composer-foot="" style={{
          display: 'flex', alignItems: 'center', flexWrap: 'wrap', columnGap: 16, rowGap: 2,
          marginTop: controls ? 4 : 6, minWidth: 0,
        }}>
          {(listening || !controls) && (
            // It takes what the settings leave of the line and wraps inside
            // that, so a dictation starting does not move them; only where
            // that is less than a few words do the settings go under it.
            <div data-composer-hints="" style={{
              ...mono, fontSize: 11, color: C.faint, display: 'flex', flexWrap: 'wrap', columnGap: 16, rowGap: 2,
              flex: '1 1 120px', minWidth: 0,
            }}>
              {listening ? (
                <>
                  {/* Not a hint any more: while it is listening this line is the one
                      place that says it still is, and for how long. */}
                  <span data-composer-recording="" style={{ color: C.accent }}>
                    {t('chatCompRecording', { clock: clock(mic.seconds) })}
                    {mic.writing ? t('chatCompWriting') : mic.engine === 'whisper' || mic.engine === 'talk' ? t('chatCompOnTheComputer') : ''}
                  </span>
                  <span>{t('chatCompOrSpaceToStop')}</span>
                  <span>{t('chatCompEscDiscards')}</span>
                </>
              ) : (
                // Only where there are no settings to show (a question's
                // window drawn large): elsewhere, New chat included, the keys
                // give their line up to them.
                <>
                  <span>⏎ {busy ? t('chatCompQueue') : t('chatCompSend')}</span>
                  <span>{t('chatCompNewline')}</span>
                  {mic.listens && <span>{t('chatCompSpaceDictate')}</span>}
                  <span>{t('chatCompKCommandPalette')}</span>
                </>
              )}
            </div>
          )}
          {!!controls && (
            <div data-chat-controls="" role="group" aria-label={t('chatSettings')} style={{
              display: 'flex', alignItems: 'center', flexWrap: 'wrap', justifyContent: 'flex-end',
              columnGap: 2, rowGap: 2, marginLeft: 'auto', minWidth: 0, maxWidth: '100%',
            }}>{controls}</div>
          )}
        </div>
      )}
      {secretBox && (
        <SecretModal
          hostKey={hostKey}
          initialLabel={secretBox.label}
          onClose={() => setSecretBox(null)}
          onSend={sendSecret}
        />
      )}
    </div>
  );
}
