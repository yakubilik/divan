import React, { useEffect, useState } from 'react';
import { structuredInput, type ApprovalResponse } from '../approval-input';
import { ApprovalForm } from './approval-form';
import { isMoney, marked, moneyWhy } from '../money';
import { Pressable, View } from 'react-native';
import * as Haptics from 'expo-haptics';
import { em, useColors } from '../theme';
import { useStore, useT } from '../store';
import { activeLang, locale as appLocale } from '../i18n';
import { Icon, SelectableText, Spinner, Text } from './ui';
import { AgentOrb } from './orb';
import { ORB_CONNECTING, ORB_QUEUED, type OrbState } from '../orb';
import { FileChip, ImageGroup, VideoBubble, VoiceBubble } from './media';
import { withSecrets } from './markdown';
import { isPhoto } from '../media-size';
import type { Attachment } from '../store';
import { ticketNotice, type TicketNotice } from '../notice';
import { NOTICE_PILL, NOTICE_ROW, STACK_GAP, type RowStatus } from '../task-row';
import { DetailLine, TaskRow } from './task-row';
import type { OutState } from '../outbox';
import { shortPath, tilde } from '../transcript';

export function UserBubble({ text, attachments, queued, held, deliveryState, onSendNow, onTicket, out, onOut, from }: {
  text: string; attachments?: Attachment[]; queued?: boolean; held?: boolean; onSendNow?: () => void; onTicket?: (n: number) => void;
  deliveryState?: string;
  /** The sending agent's name, on a note another agent's chat sent here
   *  (`from_chat` / `from_name` on the event): drawn as one line, not a bubble. */
  from?: string;
  /** A message still in the outbox (#292): on its way, or given up on. Absent
   *  for one the timeline already has, which is what "sent" looks like. */
  out?: OutState; onOut?: () => void;
}) {
  const c = useColors();
  const atts = attachments ?? [];
  // A ticket filed from this chat ended: one line, with the report behind it.
  // Read from the stored text, so a replayed history shows it the same way.
  const notice = React.useMemo(() => (atts.length ? null : ticketNotice(text)), [text, atts.length]);
  const images = atts.filter(isPhoto);
  const videos = atts.filter((a) => a.kind === 'video');
  const group = [...images, ...videos];
  const voices = atts.filter((a) => a.kind === 'audio');
  const files = atts.filter((a) => !images.includes(a) && !videos.includes(a) && !voices.includes(a));
  // A voice note sent on its own carries its transcript, or a placeholder
  // when there was none, as the message text; the bubble already says both.
  const T = useT();
  const textIsTranscript = voices.some((v) => v.use_transcript || text === T('voiceMessage') || v.transcript === text);
  const media = images.length > 0 || videos.length > 0;
  if (from !== undefined) return <AgentNoteRow from={from} text={text} attachments={atts} queued={!!queued} />;
  if (notice) {
    return (
      <View style={{ gap: 6 }}>
        <TicketNoticeRow notice={notice} queued={!!queued} onTicket={onTicket} />
        {!!notice.after && <UserBubble text={notice.after} />}
      </View>
    );
  }
  return (
    <View style={{ alignSelf: 'flex-end', maxWidth: '80%', alignItems: 'flex-end', gap: media ? 4 : 6 }}>
      {images.length > 0 && <ImageGroup items={images} group={group} />}
      {videos.map((v) => <VideoBubble key={v.path} item={v} stacked={images.length > 0} group={group} />)}
      {voices.map((v) => <VoiceBubble key={v.path} item={v}
        hideProgress={!!out || held || deliveryState === 'cancelled' || deliveryState === 'failed'} />)}
      {files.map((f) => <FileChip key={f.path} item={f} />)}
      {!!text && !textIsTranscript && (
        <View style={{ backgroundColor: c.bubble, borderWidth: 1, borderColor: out === 'failed' ? c.danger : c.line,
                       borderRadius: 18, borderBottomRightRadius: 6, borderTopRightRadius: media ? 4 : 18,
                       paddingVertical: 10, paddingHorizontal: 13, opacity: out === 'sending' ? 0.7 : 1 }}>
          <SelectableText style={{ color: c.ink, fontSize: 17, lineHeight: 24 }}>{withSecrets(text, c)}</SelectableText>
        </View>
      )}
      {queued && !out && held && (
        <View style={{ flexDirection: 'row', alignItems: 'flex-start', gap: 6 }}>
          <View style={{ marginTop: 3 }}>
            <AgentOrb state={ORB_QUEUED} label={T('tnHeld')} />
          </View>
          <Text style={{ fontSize: 12, lineHeight: 17, color: c.faint, flexShrink: 1 }}>{T('tnHeld')}</Text>
        </View>
      )}
      {queued && !out && !held && !voices.some((v) => v.transcribing) && (
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
          <AgentOrb state={ORB_QUEUED} label={T('tnQueued')} />
          <Text mono style={{ fontSize: 11, color: c.faint }}>{T('tnQueued')}</Text>
          {onSendNow && (
            <Pressable testID="send-now" onPress={onSendNow} hitSlop={8} accessibilityRole="button"
              accessibilityLabel={T('tnSendNow')}
              style={({ pressed }) => [{
                paddingHorizontal: 8, paddingVertical: 2, borderRadius: 999,
                borderWidth: 1, borderColor: c.lineStrong, backgroundColor: c.card,
              }, pressed ? { opacity: 0.6 } : null]}>
              <Text style={{ fontSize: 11, fontWeight: '600', color: c.text2 }}>{T('tnSendNow')}</Text>
            </Pressable>
          )}
        </View>
      )}
      {out === 'sending' && (
        <View testID="out-sending" style={{ flexDirection: 'row', alignItems: 'center', gap: 6, paddingRight: 4 }}>
          <Spinner size={10} color={c.faint} />
          <Text style={{ fontSize: 12, color: c.faint }}>{T('outSending')}</Text>
        </View>
      )}
      {out === 'failed' && (
        <Pressable testID="out-failed" onPress={onOut} hitSlop={8} accessibilityRole="button"
                   style={({ pressed }) => [{ flexDirection: 'row', alignItems: 'center', gap: 5, paddingRight: 4 }, pressed ? { opacity: 0.6 } : null]}>
          <Icon name="error" size={14} color={c.danger} />
          <Text style={{ fontSize: 12, color: c.danger }}>{T('outFailed')}</Text>
        </Pressable>
      )}
    </View>
  );
}

/** A message another agent sent into this chat (`divan chat send`): not the
 *  person talking, so one quiet line naming the sender, and a tap opens the
 *  full text under it, the same as the web's. The reply it started is drawn
 *  as any other. Each mount starts collapsed. */
export function AgentNoteRow({ from, text, attachments, queued }: { from: string; text: string; attachments?: Attachment[]; queued?: boolean }) {
  const c = useColors();
  const T = useT();
  const [open, setOpen] = useState(false);
  const title = T('anNote', { name: from || T('anSomeone') });
  const files = attachments ?? [];
  return (
    <View testID="agent-note" style={{ alignSelf: 'stretch', backgroundColor: c.card, borderWidth: 1, borderColor: c.line, borderRadius: 12, overflow: 'hidden' }}>
      <Pressable onPress={() => setOpen((o) => !o)} accessibilityRole="button" accessibilityState={{ expanded: open }}
        accessibilityLabel={title}
        style={({ pressed }) => ({ flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, paddingHorizontal: 12, opacity: pressed ? 0.6 : 1 })}>
        <Icon name="chat_bubble" size={15} color={c.muted} />
        <Text numberOfLines={1} style={{ flex: 1, fontSize: 13.5, color: c.ink }}>{title}</Text>
        {queued && <Text mono style={{ fontSize: 11, color: c.faint }}>{T('tnQueued')}</Text>}
        <Icon name={open ? 'expand_less' : 'expand_more'} size={16} color={c.faint} />
      </Pressable>
      {open && (
        <View style={{ borderTopWidth: 1, borderTopColor: c.line, paddingTop: 10, paddingBottom: 12, paddingHorizontal: 12, gap: 8 }}>
          {files.map((f) => <FileChip key={f.path} item={f} />)}
          <SelectableText style={{ color: c.ink, fontSize: 15, lineHeight: 22 }}>{withSecrets(text, c)}</SelectableText>
        </View>
      )}
    </View>
  );
}

const NOTICE_TONE = {
  done: { icon: 'check', color: 'ok', word: 'tnDone' },
  blocked: { icon: 'info', color: 'warn', word: 'tnBlocked' },
  failed: { icon: 'warning', color: 'danger', word: 'tnFailed' },
  ci: { icon: 'warning', color: 'danger', word: 'tnCiRed' },
  note: { icon: 'info', color: 'muted', word: 'tnFromQueue' },
} as const;

/** A ticket that ended, told to the chat that filed it (`src/notice.ts`).
 *
 *  One capsule row — its badge, title, number and pill — and a tap drops the
 *  report out under it, the same as the web's. The paragraph that tells the
 *  agent what to do is part of the stored message and of what the agent read;
 *  it is not drawn at all. The queue's report and status lines are English: in
 *  another language the row points to the agent's reply under it instead. */
export function TicketNoticeRow({ notice, queued, onTicket, index = 0 }: {
  notice: TicketNotice; queued?: boolean; onTicket?: (n: number) => void; index?: number;
}) {
  const c = useColors();
  const T = useT();
  const word = T(NOTICE_TONE[notice.state].word);
  const english = activeLang() === 'en';
  return (
    <TaskRow state={NOTICE_ROW[notice.state]} title={notice.title} meta={`#${notice.ticket}`} word={word} index={index}
      pill={NOTICE_PILL[notice.state]}
      label={`${word} #${notice.ticket}: ${notice.title}`} regionLabel={T('tnReport', { n: notice.ticket })}
      after={queued ? <Text mono style={{ fontSize: 11, color: c.faint, flexShrink: 0 }}>{T('tnQueued')}</Text> : undefined}
      details={[
        !english
          ? <Text style={{ fontSize: 15, color: c.muted }}>{T('tnToldBelow')}</Text>
          : notice.report
            ? <SelectableText style={{ color: c.ink, fontSize: 15, lineHeight: 22 }}>{withSecrets(notice.report, c)}</SelectableText>
            : <Text style={{ fontSize: 15, color: c.muted }}>{T('tnNoReport')}</Text>,
        ...(english ? notice.facts : []).map((f) => <SelectableText mono style={{ fontSize: 12, lineHeight: 18, color: c.muted }}>{f}</SelectableText>),
        onTicket ? <GoDetails ticket={notice.ticket} onPress={() => onTicket(notice.ticket)} /> : null,
      ]} />
  );
}

/** A file inside the chat's own folder, named from there. One outside it is
 *  named by its tail, or with `whole` in full: where a permission is asked
 *  for, which folder it is in is the question. */
function relPath(p: string, cwd?: string, whole = false): string {
  const base = (cwd ?? '').replace(/[\/]+$/, '');
  if (base && p.startsWith(base + '/')) return p.slice(base.length + 1);
  return whole ? tilde(p) : shortPath(p);
}

/** A flat object the way a person writes it: one pair a line, braces hugging. */
function compactJson(v: any): string {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return JSON.stringify(v, null, 1) ?? '';
  const pairs = Object.entries(v).map(([k, x]) => `${JSON.stringify(k)}: ${JSON.stringify(x)}`);
  return pairs.length ? `{ ${pairs.join(',\n  ')} }` : '{}';
}

/** The first of `keys` whose value is a string. A tool of some other server
 *  can send an object or a list under the same name (a `query` that is a
 *  structured search), which is not a line. */
function firstText(input: any, keys: string[]): string {
  for (const k of keys) if (typeof input?.[k] === 'string' && input[k]) return input[k];
  return '';
}

function toolSummary(tool: string, input: any): string {
  if (!input || typeof input !== 'object') return '';
  if (tool === 'Bash') return tilde(firstText(input, ['command']));
  const file = firstText(input, ['file_path', 'path']);
  if (file) return shortPath(file);
  return tilde(firstText(input, ['pattern', 'url', 'query', 'description', 'prompt']));
}

const SEARCH_TOOLS = new Set(['Grep', 'Glob', 'WebSearch', 'WebFetch', 'LS', 'Read']);

/** A run of tool calls, folded into one line until it is asked for.
 *  `Ran 5 commands` beats five cards between two sentences. */
export function ToolGroup({ items }: { items: { key: string; data: any; result?: any }[] }) {
  const T = useT();
  const c = useColors();
  const [open, setOpen] = useState(false);
  const failed = items.filter((i) => i.result?.is_error).length;
  const running = items.some((i) => !i.result);
  const allBash = items.every((i) => i.data.tool === 'Bash');
  const allSearch = items.every((i) => SEARCH_TOOLS.has(i.data.tool));
  const one = items.length === 1;
  const label = T(allBash ? (one ? 'ranCommand' : 'ranCommands') : allSearch ? (one ? 'ranSearch' : 'ranSearches') : one ? 'ranTool' : 'ranTools', { n: items.length });
  return (
    <View style={{ gap: 12 }}>
      <Pressable onPress={() => setOpen((o) => !o)} style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 2 }}>
        {running ? <AgentOrb state="working" /> : <Icon name={allSearch && !allBash ? 'search' : 'terminal'} size={16} color={c.muted} />}
        <Text style={{ fontSize: 13, color: c.muted }}>
          {label}{failed ? <Text style={{ color: c.danger }}> · {T(failed === 1 ? 'nError' : 'nErrors', { n: failed })}</Text> : null}
        </Text>
        <Icon name={open ? 'expand_less' : 'expand_more'} size={16} color={c.muted} />
      </Pressable>
      {open && items.map((i) => <ToolCard key={i.key} id={i.data.id} tool={i.data.tool} input={i.data.input} result={i.result} />)}
    </View>
  );
}

/** What a file change takes out and puts in: one pair for an Edit or a Write
 *  (`content`), and one for each entry of a MultiEdit's `edits`. */
export function diffSides(input: any): { old: string | null; new: string | null }[] {
  const side = (v: any) => (v != null ? String(v) : null);
  const edits: any[] = Array.isArray(input?.edits) ? input.edits : [input];
  return edits
    .map((e) => ({ old: side(e?.old_string), new: side(e?.new_string ?? e?.content) }))
    .filter((s) => s.old != null || s.new != null);
}

/** The lines of a change, each side cut to `max`. With `more`, what was cut is
 *  said in a row under them that opens the change whole. */
function DiffLines({ input, pad = 12, max = 8, more = false }: { input: any; pad?: number; max?: number; more?: boolean }) {
  const c = useColors();
  const T = useT();
  const [whole, setWhole] = useState(false);
  const sides = diffSides(input);
  if (!sides.length) return null;
  const cap = more && whole ? Infinity : max;
  let hidden = 0;
  const lines = (s: string | null, sign: '−' | '+', at: number) => {
    if (s == null) return [];
    const all = s.split('\n');
    hidden += Math.max(0, all.length - cap);
    return all.slice(0, cap).map((t, i) => (
      <Text key={`${at}${sign}${i}`} mono
        style={{ fontSize: 11, lineHeight: 11 * 1.6, paddingHorizontal: pad,
                 backgroundColor: sign === '−' ? c.dangerBg : c.okBg, color: sign === '−' ? c.danger : c.ok }}>
        {sign} {t}
      </Text>
    ));
  };
  const drawn = sides.map((s, i) => (
    <View key={i} style={i ? { marginTop: 6 } : undefined}>{lines(s.old, '−', i)}{lines(s.new, '+', i)}</View>
  ));
  return (
    <View>
      {drawn}
      {more && (hidden > 0 || whole) && (
        <Pressable accessibilityRole="button" onPress={() => setWhole((w) => !w)} hitSlop={4}
          style={{ paddingVertical: 6, paddingHorizontal: pad }}>
          <Text mono style={{ fontSize: 11, color: c.muted, textDecorationLine: 'underline' }}>
            {whole ? T('wgShowLess') : T('bdShowMore', { n: hidden })}
          </Text>
        </Pressable>
      )}
    </View>
  );
}

/** How much of a command the card shows before it says the rest is there. */
export const SHOWN_CHARS = 240;
export const SHOWN_LINES = 8;

/** A command or a tool's input, cut where the card stops showing it: what is
 *  drawn, and how many characters are left out. Nothing is cut where the whole
 *  of it fits. */
export function cut(text: string, chars = SHOWN_CHARS, lines = SHOWN_LINES): { shown: string; hidden: number } {
  let end = Math.min(text.length, chars);
  let at = -1;
  for (let n = 0; n < lines; n++) {
    at = text.indexOf('\n', at + 1);
    if (at < 0) break;
  }
  if (at >= 0) end = Math.min(end, at);
  return end >= text.length ? { shown: text, hidden: 0 } : { shown: text.slice(0, end), hidden: text.length - end };
}

/** What a waiting permission is for, whole: the command a shell call runs,
 *  else every argument the tool was given. The daemon's `preview` is a line of
 *  it cut for a list, and is what is left where the input says nothing. */
export function askedFor(tool: string, input: any, preview: string): string {
  if (tool === 'Bash' && typeof input?.command === 'string' && input.command) return input.command;
  if (input && typeof input === 'object' && !Array.isArray(input) && Object.keys(input).length) return compactJson(input);
  return preview;
}

/** The command in a waiting card, with the part past the card's length behind a
 *  row that says how much there is and opens it. */
function AskedFor({ text }: { text: string }) {
  const c = useColors();
  const T = useT();
  const [whole, setWhole] = useState(false);
  const part = cut(text);
  const hidden = part.hidden > 0;
  return (
    <>
      <Text mono selectable style={{ fontSize: 12.5, lineHeight: 12.5 * 1.5, color: c.ink }}>
        {whole || !hidden ? text : `${part.shown}…`}
      </Text>
      {hidden && (
        <Pressable accessibilityRole="button" onPress={() => setWhole((w) => !w)} hitSlop={6} style={{ marginTop: 6 }}>
          <Text mono style={{ fontSize: 11.5, color: c.muted, textDecorationLine: 'underline' }}>
            {whole ? T('wgShowLess') : T('bdShowMore', { n: part.hidden })}
          </Text>
        </Pressable>
      )}
    </>
  );
}

const ERR_LINE = /fail|error|✕|✗|exception|traceback|denied/i;

export function ToolCard({ id, tool, input, result }: { id?: string; tool: string; input: any; result?: { output: string; is_error: boolean } }) {
  const T = useT();
  const c = useColors();
  const [open, setOpen] = useState(false);
  // What the agent this call started is doing. It used to say this in the
  // conversation itself, in its own voice, which read as the assistant
  // answering something nobody asked.
  const act = useStore((s) => (id ? s.agentActivity[id] : undefined));
  const summary = toolSummary(tool, input);
  const isEdit = (tool === 'Edit' || tool === 'MultiEdit' || tool === 'Write') && (input?.old_string != null || input?.content != null);
  const pending = !result;
  const added = isEdit ? String(input.new_string ?? input.content ?? '').split('\n').length : 0;
  const removed = isEdit && input.old_string != null ? String(input.old_string).split('\n').length : 0;
  const output = result?.output || T('empty');
  return (
    <View style={{ backgroundColor: c.card, borderWidth: 1, borderColor: c.line, borderRadius: 12, overflow: 'hidden' }}>
      <Pressable onPress={() => setOpen((o) => !o)} style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 9, paddingHorizontal: 12 }}>
        {pending ? <Spinner /> : <Icon name={result.is_error ? 'close' : 'check'} size={16} color={result.is_error ? c.danger : c.ok} />}
        <Text style={{ fontSize: 13, fontWeight: '600' }}>{tool}</Text>
        <Text mono numberOfLines={1} style={{ fontSize: 11.5, color: c.muted, flex: 1 }}>{summary}</Text>
        {isEdit && <Text mono style={{ fontSize: 11, color: c.ok }}>+{added}</Text>}
        {isEdit && removed > 0 && <Text mono style={{ fontSize: 11, color: c.danger }}>−{removed}</Text>}
        {!isEdit && !pending && <Icon name={open ? 'expand_less' : 'expand_more'} size={16} color={c.faint} />}
      </Pressable>
      {pending && act && (
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6, borderTopWidth: 1, borderTopColor: c.line, paddingTop: 7, paddingBottom: 8, paddingLeft: 32, paddingRight: 12 }}>
          <View style={{ width: 6, height: 6, borderRadius: 3, backgroundColor: c.ink }} />
          <Text mono numberOfLines={1} style={{ fontSize: 11, color: c.muted, flex: 1 }}>{act.tool ? `${act.tool}  ` : ''}{act.text || ''}</Text>
          {act.tools > 0 && <Text mono style={{ fontSize: 11, color: c.faint }}>{T('nTools', { n: act.tools })}</Text>}
        </View>
      )}
      {isEdit && (
        <View style={{ borderTopWidth: 1, borderTopColor: c.line }}>
          <DiffLines input={input} max={open ? 40 : 6} />
        </View>
      )}
      {isEdit && open && result?.is_error && (
        <View style={{ borderTopWidth: 1, borderTopColor: c.line, paddingVertical: 8, paddingHorizontal: 12 }}>
          <Text mono selectable numberOfLines={12} style={{ fontSize: 11, lineHeight: 11 * 1.55, color: c.danger }}>{output.slice(0, 2000)}</Text>
        </View>
      )}
      {open && !isEdit && (
        <View style={{ borderTopWidth: 1, borderTopColor: c.line, paddingVertical: 8, paddingHorizontal: 12, gap: 6 }}>
          <Text mono style={{ fontSize: 10, letterSpacing: em(10, 0.08), textTransform: 'uppercase', color: c.faint }}>{T('toolInput')}</Text>
          <View style={{ backgroundColor: c.code, borderRadius: 6, paddingVertical: 6, paddingHorizontal: 8 }}>
            <Text mono selectable numberOfLines={14} style={{ fontSize: 11, lineHeight: 11 * 1.55, color: c.text2 }}>
              {tilde(compactJson(input)).slice(0, 1500)}
            </Text>
          </View>
          {result && (
            <>
              <Text mono style={{ fontSize: 10, letterSpacing: em(10, 0.08), textTransform: 'uppercase', color: c.faint }}>{T('toolOutput')}</Text>
              <View style={{ backgroundColor: c.code, borderRadius: 6, paddingVertical: 6, paddingHorizontal: 8 }}>
                <Text mono selectable numberOfLines={24} style={{ fontSize: 11, lineHeight: 11 * 1.55, color: c.text2 }}>
                  {output.slice(0, 4000).split('\n').map((l, i, all) => (
                    <Text key={i} style={result.is_error && ERR_LINE.test(l) ? { color: c.danger } : undefined}>{l}{i < all.length - 1 ? '\n' : ''}</Text>
                  ))}
                </Text>
              </View>
            </>
          )}
        </View>
      )}
    </View>
  );
}

/** Text with its amounts of money (and, with `stars`, any `**` run) picked out in amber. */
function Marked({ text, stars }: { text: string; stars?: boolean }) {
  const c = useColors();
  return <>{marked(text, stars).map((p, i) => p.hot
    ? <Text key={i} style={{ backgroundColor: c.warnBg, color: c.warn, fontWeight: '600' }}>{p.text}</Text>
    : <Text key={i}>{p.text}</Text>)}</>;
}

export function ApprovalCard({ tool, input, preview, danger, decision, why, onDecide, cwd, reason }: {
  tool: string; input?: any; preview: string; danger: boolean; decision: string | null; why?: string | null; cwd?: string; reason?: string | null;
  onDecide: (d: 'allow' | 'allow_session' | 'deny', response?: ApprovalResponse) => void | Promise<void>;
}) {
  const T = useT();
  const c = useColors();
  const resolved = !!decision;
  const edit = tool === 'Edit' || tool === 'Write' || tool === 'MultiEdit';
  const money = isMoney(reason);
  const file = String(input?.file_path ?? input?.path ?? preview.replace(/^\S+\s/, '') ?? '');
  const path = edit ? relPath(file, cwd, !resolved) : '';
  // One answer per question. A second tap while the first is on its way would
  // reach a computer that has already taken the answer, and say it failed.
  // An answer that did not arrive frees the buttons for another try; one that
  // did keeps them until the card turns into what was decided.
  const [busy, setBusy] = useState(false);
  const sending = React.useRef(false);
  const decide = async (d: 'allow' | 'allow_session' | 'deny') => {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium).catch(() => {});
    try { await onDecide(d); }
    catch { sending.current = false; setBusy(false); }
  };

  if (resolved) {
    const outcome = decision === 'deny' ? { icon: 'block', text: T('denied'), color: c.danger }
      : decision === 'allow_session' ? { icon: 'verified', text: T('allowedSession'), color: c.ok }
      // Nobody said no: it ran out of time, or a restart dropped it — and it did not run.
      : decision === 'expired' ? { icon: 'block', text: T(why === 'restart' ? 'approvalDropped' : 'approvalExpired'), color: c.faint }
      : { icon: 'check_circle', text: T('allowed'), color: c.ok };
    return (
      <View style={{ backgroundColor: c.card, borderWidth: 1, borderColor: c.line, borderRadius: 14, padding: 12, gap: 8 }}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
          <Icon name="lock" size={15} color={c.faint} />
          {edit && <Text mono style={{ fontSize: 11, fontWeight: '600', letterSpacing: em(11, 0.08), color: c.faint }}>{tool.toUpperCase()}</Text>}
          <View style={{ flex: 1 }} />
          <Text mono numberOfLines={1} style={{ fontSize: 11, color: c.muted, flexShrink: 1 }}>{edit ? path : tool}</Text>
        </View>
        {money ? (
          <Text numberOfLines={3} style={{ fontSize: 13, lineHeight: 19, color: c.muted }}>{moneyWhy(input, reason)}</Text>
        ) : edit ? (
          <View style={{ borderRadius: 6, overflow: 'hidden', opacity: 0.7 }}><DiffLines input={input} pad={8} max={6} /></View>
        ) : (
          <Text mono numberOfLines={3} style={{ fontSize: 12, color: c.muted }}>{tilde(preview)}</Text>
        )}
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
          <Icon name={outcome.icon} size={16} color={outcome.color} />
          <Text style={{ fontSize: 13, fontWeight: '600', color: outcome.color }}>{outcome.text}</Text>
        </View>
      </View>
    );
  }

  if (structuredInput(input)) return <View style={{ backgroundColor: c.card, borderWidth: 1, borderColor: c.lineStrong, borderRadius: 14, padding: 12, gap: 10 }}>
    <Text>{tool}</Text><ApprovalForm input={input} onDecide={onDecide} />
  </View>;

  const buttons = (
    <View style={{ flexDirection: 'row', gap: 8, opacity: busy ? 0.5 : 1 }}>
      <Pressable disabled={busy} onPress={() => void decide('deny')} style={({ pressed }) => [{ flex: 1, alignItems: 'center', padding: 10, borderRadius: 10, borderWidth: 1, borderColor: c.lineStrong }, pressed && { backgroundColor: c.fill }]}>
        <Text style={{ fontSize: 14, fontWeight: '600' }}>{T('deny')}</Text>
      </Pressable>
      <Pressable disabled={busy} onPress={() => void decide('allow')} style={({ pressed }) => [{ flex: 1, alignItems: 'center', padding: 10, borderRadius: 10, backgroundColor: c.accent }, pressed && { opacity: 0.8 }]}>
        <Text style={{ fontSize: 14, fontWeight: '600', color: '#FFFFFF' }}>{T('allow')}</Text>
      </Pressable>
    </View>
  );

  if (money) return (
    <View style={{ backgroundColor: c.card, borderWidth: 1.5, borderColor: c.warn, borderRadius: 14,
                   padding: 12, gap: 10, boxShadow: c.shadow.raised }}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
        <Icon name="warning" size={16} color={c.warn} />
        <Text style={{ fontSize: 15, fontWeight: '600', flexShrink: 1 }}><Marked text={T('moneyTitle')} stars /></Text>
      </View>
      <Text selectable style={{ fontSize: 15, lineHeight: 22, color: c.ink }}><Marked text={moneyWhy(input, reason)} /></Text>
      {buttons}
    </View>
  );

  const tone = danger ? c.danger : c.accentText;
  return (
    <View style={{ backgroundColor: c.card, borderWidth: danger ? 1.5 : 1, borderColor: danger ? c.danger : c.lineStrong, borderRadius: 14,
                   padding: 12, gap: 10, boxShadow: c.shadow.raised }}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
        <Icon name={danger ? 'warning' : 'lock'} size={danger ? 16 : 15} color={tone} />
        <Text mono style={{ fontSize: 11, fontWeight: '600', letterSpacing: em(11, 0.08), color: tone }}>{danger ? T('danger') : T('pending')}</Text>
        <View style={{ flex: 1 }} />
        <Text mono numberOfLines={1} style={{ fontSize: 11, color: c.muted, flexShrink: 1 }}>{tool}</Text>
      </View>
      <View style={[{ borderRadius: 8, paddingVertical: 9, paddingHorizontal: 10 },
        danger ? { backgroundColor: c.dangerBg } : { backgroundColor: c.code, borderWidth: 1, borderColor: c.line }]}>
        {edit
          ? <Text mono selectable style={{ fontSize: 12.5, lineHeight: 12.5 * 1.5, color: c.ink }}>{path}</Text>
          : <AskedFor text={tilde(askedFor(tool, input, preview))} />}
        {edit && <View style={{ marginTop: 8, marginHorizontal: -10, borderRadius: 6, overflow: 'hidden' }}><DiffLines input={input} pad={10} max={8} more /></View>}
      </View>
      {/* Why the computer stopped to ask, in the guard's own words. */}
      {!!reason && <Text selectable style={{ fontSize: 13, lineHeight: 19, color: danger ? c.danger : c.muted }}>{reason}</Text>}
      {buttons}
      {!danger && (
        <Pressable disabled={busy} onPress={() => void decide('allow_session')} hitSlop={6} style={{ alignItems: 'center', opacity: busy ? 0.5 : 1 }}>
          <Text style={{ fontSize: 12, color: c.muted, textDecorationLine: 'underline' }}>{T('allowSession', { tool })}</Text>
        </Pressable>
      )}
    </View>
  );
}

export function TurnFooter({ cost, duration, error, usage, stopReason }: { cost?: number | null; duration?: number | null; error?: string; usage?: any; stopReason?: string | null }) {
  const T = useT();
  const c = useColors();
  if (error) return <Text style={{ fontSize: 13, lineHeight: 19, color: c.danger }}>{T('errorPrefix')}{error}</Text>;
  const parts = [];
  if (stopReason === 'interrupted') parts.push(T('stopped'));
  if (cost != null) parts.push(`$${cost.toFixed(3)}`);
  const tok = usage?.output_tokens ?? usage?.total_tokens;
  if (cost == null && tok) parts.push(T('nTok', { n: tok >= 1000 ? (tok / 1000).toFixed(1) + 'k' : tok }));
  if (duration != null) parts.push(T('durSec', { n: Math.round(duration / 1000) }));
  if (!parts.length) return null;
  return <Text mono style={{ fontSize: 11, color: c.faint }}>{parts.join(' · ')}</Text>;
}

/** The pool moved this chat onto another sign-in, mid-answer or between turns.
 *
 *  Worth a line of its own rather than a footnote: the session that answers
 *  after it is not the session that answered before, and it was handed a
 *  summary of the chat rather than the chat. When there was nowhere to move
 *  to, the same line says that instead — the turn is about to run into a real
 *  limit and the reader should not have to guess why. */
export function SwitchNote({ to, until, label, from, window: win, reason }: { to?: string | null; until?: number | null; label?: string; from?: string; window?: string; reason?: string }) {
  const T = useT();
  const c = useColors();
  const back = until ? new Date(until * 1000).toLocaleTimeString(appLocale(), { hour: '2-digit', minute: '2-digit', hour12: false }) : null;
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, borderTopWidth: 1, borderBottomWidth: 1, borderColor: c.line, paddingVertical: 7 }}>
      <Icon name="swap_horiz" size={16} color={c.muted} />
      <Text style={{ fontSize: 12, color: c.muted, flex: 1, lineHeight: 17 }}>
        {to ? (
          <>
            {T('poolMovedTo')}<Text style={{ color: c.ink, fontWeight: '600' }}>{label || to}</Text>
            {from ? `: ${reason === 'auth' ? T('poolSignedOut', { from }) : T('poolReached', { from, window: win || T('limPlan') })}` : ''}
          </>
        ) : back ? T('poolExhaustedUntil', { time: back }) : T('poolExhausted')}
      </Text>
    </View>
  );
}

/** What Hermes's review after a turn wrote to its skills or memory, in Hermes's own words. */
export function LearnedNote({ actions }: { actions: string[] }) {
  const T = useT();
  const c = useColors();
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 4 }}>
      <Icon name="edit_square" size={16} color={c.muted} />
      <Text style={{ fontSize: 12, color: c.muted, flex: 1, lineHeight: 17 }}>
        {T('hermesLearned')}{actions.join(' · ')}
      </Text>
    </View>
  );
}

/** One quiet line while a turn runs: a dot with a halo, then elapsed · tokens ·
 *  open tools · what it is doing. */
export function WorkingRow({ phase, orb = 'working', since, tokens, tools, hint }: {
  phase: string;
  /** What the turn is doing, as an orb (`src/orb.ts`): a tool, or thinking. */
  orb?: OrbState;
  since: number; tokens?: number; tools?: number; hint?: string;
}) {
  const T = useT();
  const c = useColors();
  // The clock ticks here, in the one row that shows it: ticking the screen
  // would redraw every message in the chat once a second.
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const seconds = (now - since) / 1000;
  const secs = Math.max(0, Math.floor(seconds));
  const time = `${Math.floor(secs / 60)}${T('unitMin')} ${String(secs % 60).padStart(2, '0')}${T('unitSec')}`;
  const parts = [time];
  if (tokens) parts.push(`${tokens >= 1000 ? (tokens / 1000).toFixed(1) + T('unitK') : tokens} ${T('unitTok')}`);
  if (tools) parts.push(`${tools} ${T('unitTool')}`);
  parts.push(phase);
  return (
    <View style={{ gap: 4 }}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
        <AgentOrb state={orb} label={phase} style={{ marginHorizontal: -4 }} />
        <Text mono numberOfLines={1} style={{ fontSize: 12, color: c.text2, flexShrink: 1 }}>{parts.join(' · ')}</Text>
      </View>
      {!!hint && (
        <Text numberOfLines={2} style={{ fontSize: 13, lineHeight: 13 * 1.45, color: c.faint, paddingLeft: 16 }}>{hint}</Text>
      )}
    </View>
  );
}

/** What the model is thinking, while it thinks: the tail of it, three lines. */
export function ThinkingRow({ text }: { text: string }) {
  const c = useColors();
  return (
    <View style={{ flexDirection: 'row', gap: 8, alignItems: 'flex-start' }}>
      <AgentOrb state="solving" label={text} />
      <Text numberOfLines={3} style={{ flex: 1, fontSize: 13, lineHeight: 13 * 1.45, color: c.muted, fontStyle: 'italic' }}>…{text}</Text>
    </View>
  );
}

/** Thin band under the header while the socket is down. */
export function ConnectionBanner({ text }: { text: string }) {
  const c = useColors();
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6, backgroundColor: c.warnBg, padding: 6 }}>
      <AgentOrb state={ORB_CONNECTING} label={text} />
      <Text style={{ fontSize: 12, fontWeight: '500', color: c.warn }}>{text}</Text>
    </View>
  );
}

/** A transcript still on its way: bubbles and lines in the shape of a chat. */
export function TranscriptSkeleton() {
  const c = useColors();
  const Bar = ({ w }: { w: `${number}%` }) => <View style={{ height: 11, width: w, borderRadius: 4, backgroundColor: c.line }} />;
  return (
    <View accessibilityLabel="loading" style={{ gap: 14, paddingBottom: 4 }}>
      <View style={{ alignSelf: 'flex-end', width: '62%', height: 44, borderRadius: 18, borderBottomRightRadius: 6, backgroundColor: c.line }} />
      <View style={{ gap: 7 }}><Bar w="92%" /><Bar w="80%" /><Bar w="55%" /></View>
      <View style={{ height: 38, width: '100%', borderRadius: 12, backgroundColor: c.fill }} />
      <View style={{ alignSelf: 'flex-end', width: '48%', height: 44, borderRadius: 18, borderBottomRightRadius: 6, backgroundColor: c.line }} />
      <View style={{ gap: 7 }}><Bar w="88%" /><Bar w="66%" /></View>
    </View>
  );
}

/** A card this conversation filed, as a capsule row under the message: its
 *  real status, its title and its number. A tap drops the card open in the
 *  chat; only its Go details button leaves for the ticket. Several filed in one
 *  turn stack 8 pt apart and arrive one after another (`index`). */
export function CardLink({ ticket, column, status, title, detail, onPress, index = 0 }: {
  ticket: number;
  /** The word for where it is: its board column, or its status in the queue. */
  column: string;
  status: RowStatus;
  title: string; detail?: string; onPress: () => void; index?: number;
}) {
  const c = useColors();
  const T = useT();
  return (
    <TaskRow state={status.state} round={status.round} title={title} meta={`#${ticket}`} word={column} index={index}
      label={`${column}: ${title}`} regionLabel={T('chCardOpen', { n: ticket })}
      details={[
        <DetailLine label={column} meta={`#${ticket}`} />,
        <SelectableText style={{ color: c.ink, fontSize: 15, lineHeight: 22 }}>{title}</SelectableText>,
        detail ? <SelectableText style={{ color: c.text2, fontSize: 14, lineHeight: 20 }}>{detail}</SelectableText> : null,
        <GoDetails ticket={ticket} onPress={onPress} />,
      ]} />
  );
}

/** Tickets filed in one turn, stacked. */
export function TaskStack({ children }: { children: React.ReactNode }) {
  return <View style={{ alignSelf: 'stretch', gap: STACK_GAP }}>{children}</View>;
}

/** The one control in an opened ticket that leaves the chat for it. */
function GoDetails({ ticket, onPress }: { ticket: number; onPress: () => void }) {
  const c = useColors();
  const T = useT();
  return (
    <Pressable accessibilityRole="link" accessibilityLabel={T('chGoDetailsOf', { n: ticket })} onPress={onPress} hitSlop={6}
      style={({ pressed }) => ({ alignSelf: 'flex-start', flexDirection: 'row', alignItems: 'center', gap: 4, minHeight: 32,
                                 paddingVertical: 6, paddingHorizontal: 12, borderRadius: 10, borderWidth: 1,
                                 borderColor: c.lineStrong, opacity: pressed ? 0.6 : 1 })}>
      <Text style={{ fontSize: 13.5, fontWeight: '600', color: c.ink }}>{T('chGoDetails')}</Text>
      <Icon name="chevron_right" size={16} color={c.ink} />
    </Pressable>
  );
}
