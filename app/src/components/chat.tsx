import React, { useEffect, useState } from 'react';
import { structuredInput, type ApprovalResponse } from '../approval-input';
import { ApprovalForm } from './approval-form';
import { isMoney, marked, moneyWhy } from '../money';
import { Pressable, StyleSheet, View } from 'react-native';
import { AstRenderer, MarkdownIt, renderRules, stringToTokens, tokensToAST } from 'react-native-markdown-display';
// @ts-ignore - exported at runtime, absent from the package's typings
import { removeTextStyleProps, styles as mdDefaults } from 'react-native-markdown-display';
// The three passes the library's own `parser()` runs between tokens and AST.
// Not re-exported, so they are reached by path; building the AST here is what
// lets the keys be ours (see below).
// @ts-ignore
import { cleanupTokens } from 'react-native-markdown-display/src/lib/util/cleanupTokens';
// @ts-ignore
import groupTextTokens from 'react-native-markdown-display/src/lib/util/groupTextTokens';
// @ts-ignore
import omitListItemParagraph from 'react-native-markdown-display/src/lib/util/omitListItemParagraph';
import * as Haptics from 'expo-haptics';
import { em, family, useColors, type Palette } from '../theme';
import { brandChanges } from '../brand';
import { useStore, useT } from '../store';
import { activeLang, locale as appLocale, t as tl } from '../i18n';
import { Icon, SelectableText, Spinner, Text } from './ui';
import { AgentOrb } from './orb';
import { ORB_CONNECTING, ORB_QUEUED, ORB_WRITING, type OrbState } from '../orb';
import { FileChip, ImageGroup, VideoBubble, VoiceBubble } from './media';
import { CodeBlock } from './code';
import { SecretChip } from './secret-chip';
import { parseShareUrl, shareMarkdown } from '../secret-share';
import { Diagram } from './diagram';
import { fenceLang, fenceView, markClosedFences } from '../mermaid';
import { isPhoto } from '../media-size';
import type { Attachment } from '../store';
import { ticketNotice, type TicketNotice } from '../notice';
import { NOTICE_PILL, NOTICE_ROW, STACK_GAP, type RowStatus } from '../task-row';
import { DetailLine, TaskRow } from './task-row';
import type { OutState } from '../outbox';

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

/** The parser hands code blocks one trailing newline more than was written. */
function trimEnd(content: string): string {
  return typeof content === 'string' && content.endsWith('\n') ? content.slice(0, -1) : content;
}

/** Markdown builds every line out of plain <Text>, and a <Text> that is not
 *  `selectable` cannot be dragged through on iOS — so there was no way to take
 *  part of an answer, only the whole message. Copying one command out of a code
 *  block is the common case, and it was the one case that could not be done.
 *
 *  Only the rules that actually render text are replaced; everything else stays
 *  on the library's own defaults. */
/** Whether a node has a link anywhere under it. */
function hasLink(node: any): boolean {
  return node?.type === 'link' || node?.type === 'blocklink'
    || (Array.isArray(node?.children) && node.children.some(hasLink));
}

export const rules = {
  /** The library wraps every run of plain text in a `<Text>` of its own. Inside
   *  a `selectable` paragraph those are separate native text nodes, and iOS
   *  rounds a selection up to the whole node — so dragging out one sentence, or
   *  one path, took the entire paragraph instead.
   *
   *  A run with nothing inherited is returned as a bare string, which leaves the
   *  paragraph holding flat text that can be dragged through. Bold, italic and
   *  links keep their own wrappers, so nothing loses its styling; a run that
   *  *does* carry inherited style — a heading, whose block rule is a `View` and
   *  passes its font down rather than applying it — keeps the `<Text>`, because
   *  dropping it there would drop the heading's type with it. */
  text: (node: any, _children: any, _parent: any, styles: any, inherited: any = {}) =>
    (inherited && Object.keys(inherited).length
      ? <Text key={node.key} style={[inherited, styles.text]}>{node.content}</Text>
      : node.content),
  /** The paragraph is the unit a person drags through, so it is the one
   *  `SelectableText` — on iOS a read-only text field, because a <Text> there
   *  only ever copies the whole of itself.
   *
   *  Except a paragraph with a link in it. A run with `onPress` does nothing
   *  inside a text field, and a link that cannot be pressed is worse than a
   *  paragraph that copies whole, so that one stays a <Text>. */
  textgroup: (node: any, children: any, _parent: any, styles: any) => (
    hasLink(node)
      ? <Text key={node.key} selectable style={styles.textgroup}>{children}</Text>
      : <SelectableText key={node.key} style={[styles.body, styles.textgroup, { alignSelf: 'stretch', flexGrow: 1, flexShrink: 1 }]}>{children}</SelectableText>
  ),
  code_inline: (node: any, _children: any, _parent: any, styles: any, inherited: any = {}) => (
    <Text key={node.key} selectable style={[inherited, styles.code_inline]}>{node.content}</Text>
  ),
  code_block: (node: any) => <CodeBlock key={node.key} lang="" code={trimEnd(node.content)} />,
  /** A key the agent shared (`secret-share.ts`) arrives as a link to our own
   *  scheme; it is drawn as the chip that copies it. Every other link is the
   *  library's. */
  link: (node: any, children: any, parent: any, styles: any, onLinkPress: any) => {
    const share = parseShareUrl(node.attributes?.href ?? '');
    return share
      ? <SecretChip key={node.key} share={share} />
      : (renderRules as any).link(node, children, parent, styles, onLinkPress);
  },
  /** A closed ```mermaid fence is drawn (`diagram.tsx`); every other fence,
   *  and a mermaid one still being written, is code. */
  fence: (node: any) => (fenceView(node) === 'diagram'
    ? <Diagram key={node.key} code={trimEnd(node.content)} />
    : <CodeBlock key={node.key} lang={fenceLang(node.sourceInfo)} code={trimEnd(node.content)} />),
  /** A picture the agent wrote into its answer by address. Only one inside the
   *  message itself (`data:`) is drawn as it arrives; one that lives on a
   *  server is a line naming it, and the phone asks that server for it when
   *  the line is tapped. Reading a message sends nothing anywhere. */
  image: (node: any, children: any, parent: any, styles: any) => {
    const src = String(node.attributes?.src ?? '');
    const draw = (from: string[]) => (renderRules as any).image(node, children, parent, styles, from, null);
    if (INLINE_IMAGES.some((p) => src.toLowerCase().startsWith(p))) return draw(INLINE_IMAGES);
    if (!/^https?:\/\//i.test(src)) return null;
    return <RemoteImage key={node.key} src={src} alt={String(node.attributes?.alt ?? '')} draw={() => draw([src])} />;
  },
  list_item: (node: any, children: any, parent: any, styles: any, inherited: any = {}) => {
    // The nearest list is the one this item is in; an ordered list further
    // out must not number the bullets nested under one of its steps.
    const list = parent.find((p: any) => p.type === 'ordered_list' || p.type === 'bullet_list');
    const mark = list?.type === 'ordered_list' ? `${Number(list.attributes?.start ?? 1) + node.index}.` : '•';
    return (
      <View key={node.key} style={styles._VIEW_SAFE_list_item}>
        <Text style={[inherited, styles.bullet_list_icon]}>{mark}</Text>
        <View style={styles._VIEW_SAFE_bullet_list_content}>{children}</View>
      </View>
    );
  },
};

/** The pictures a message may carry inside itself, drawn without asking. */
const INLINE_IMAGES = ['data:image/png;base64', 'data:image/gif;base64', 'data:image/jpeg;base64'];

/** A picture on a server, named until it is asked for: its caption, else the
 *  server it is on. One tap loads it in place. */
function RemoteImage({ src, alt, draw }: { src: string; alt: string; draw: () => React.ReactNode }) {
  const c = useColors();
  const [shown, setShown] = useState(false);
  if (shown) return <>{draw()}</>;
  const where = src.replace(/^https?:\/\//i, '').split(/[/?#]/)[0];
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={alt || where} onPress={() => setShown(true)} hitSlop={4}
      style={({ pressed }) => [{ flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start', marginBottom: 9,
        paddingVertical: 6, paddingHorizontal: 10, borderRadius: 10, borderWidth: 1, borderColor: c.line, backgroundColor: c.card },
        pressed && { opacity: 0.6 }]}>
      <Icon name="photo_library" size={18} color={c.muted} />
      <Text numberOfLines={1} style={{ flexShrink: 1, fontSize: 14, color: c.text2 }}>{alt || where}</Text>
    </Pressable>
  );
}

/** Markdown, rendered so that a message can grow a token at a time.
 *
 *  The library stamps every node it parses - the root view included - with a
 *  fresh `getUniqueID()`. React reads those as keys, so each render was an
 *  entirely new tree: every view in the message torn down and rebuilt. Free
 *  for a message that arrives finished, quadratic for one that streams. A long
 *  answer rebuilt hundreds of native views dozens of times a second and the
 *  chat stopped responding until it was left and re-entered, which is exactly
 *  what it took to make it flow again.
 *
 *  So the AST is built here and keyed by position in the tree: the paragraph
 *  that was there a token ago keeps its key, and React updates what changed
 *  instead of replacing all of it. The renderer and its stylesheet are built
 *  once per theme, for the same reason. */
// `linkify`: an answer hands over a bare URL far more often than a Markdown
// link, and a URL that cannot be pressed has been handed over half way.
const MD = MarkdownIt({ typographer: true, linkify: true });

/** The library's own style merge: defaults under ours, plus the `_VIEW_SAFE_`
 *  twin of each entry that the render rules reach for on container nodes. */
function buildStyles(custom: Record<string, any>) {
  const out: Record<string, any> = {};
  for (const k of Object.keys(mdDefaults as any)) out[k] = { ...(mdDefaults as any)[k], ...StyleSheet.flatten(custom[k]) };
  for (const k of Object.keys(custom)) if (!out[k]) out[k] = { ...StyleSheet.flatten(custom[k]) };
  for (const k of Object.keys(out)) out['_VIEW_SAFE_' + k] = (removeTextStyleProps as any)(out[k]);
  return StyleSheet.create(out);
}

function mdStyles(c: Palette) {
  const sans = family(400, false);
  return {
    body: { color: c.text2, fontSize: 17, lineHeight: 24, fontFamily: sans },
    paragraph: { marginTop: 0, marginBottom: 9, flexWrap: 'wrap', flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'flex-start', width: '100%' },
    heading1: { color: c.ink, fontSize: 22, lineHeight: 28, fontFamily: family(600, false), marginBottom: 9 },
    heading2: { color: c.ink, fontSize: 19, lineHeight: 25, fontFamily: family(600, false), marginBottom: 9 },
    heading3: { color: c.ink, fontSize: 17, lineHeight: 22, fontFamily: family(600, false), marginBottom: 9 },
    heading4: { color: c.ink, fontSize: 17, lineHeight: 22, fontFamily: family(600, false), marginBottom: 9 },
    strong: { fontFamily: family(600, false), color: c.ink },
    em: { fontStyle: 'italic' },
    link: { color: c.ink, textDecorationLine: 'underline' },
    bullet_list: { marginBottom: 9, gap: 3 },
    ordered_list: { marginBottom: 9, gap: 3 },
    list_item: { flexDirection: 'row', justifyContent: 'flex-start', gap: 8 },
    bullet_list_icon: { color: c.faint, marginLeft: 0, marginRight: 0, lineHeight: 22.5 },
    bullet_list_content: { flex: 1 },
    ordered_list_icon: { color: c.faint },
    code_inline: { fontFamily: family(400, true), fontSize: 14, backgroundColor: c.fill, color: c.text2, borderRadius: 4, borderWidth: 0, paddingHorizontal: 4, paddingVertical: 1 },
    blockquote: { backgroundColor: 'transparent', borderLeftWidth: 2, borderLeftColor: c.lineStrong, paddingHorizontal: 10, marginLeft: 0, marginBottom: 9 },
    hr: { backgroundColor: c.line, height: 1, marginVertical: 6 },
    table: { borderWidth: 1, borderColor: c.line, borderRadius: 10, overflow: 'hidden', backgroundColor: c.card, marginBottom: 9 },
    thead: { backgroundColor: c.code },
    tr: { borderBottomWidth: 0, borderTopWidth: 1, borderColor: c.line, flexDirection: 'row' },
    th: { flex: 1, paddingVertical: 6, paddingHorizontal: 10, fontFamily: family(600, false), color: c.ink, fontSize: 13 },
    td: { flex: 1, paddingVertical: 6, paddingHorizontal: 10, fontSize: 13, color: c.ink },
  } as const;
}

/** One renderer per scheme, built for the brand as it stands: its styles bake
 *  in the palette and `family()`, so a brand that arrives, is replaced or has
 *  its fonts finish loading (each one a `brandChanges()` tick) starts afresh. */
const renderers = new Map<string, any>();
let renderersFor = -1;
function rendererFor(c: Palette) {
  const v = brandChanges();
  if (v !== renderersFor) { renderers.clear(); renderersFor = v; }
  let r = renderers.get(c.scheme);
  if (!r) {
    r = new (AstRenderer as any)(
      { ...renderRules, ...rules },
      buildStyles(mdStyles(c) as any),
      undefined,   // onLinkPress - the library's default opener
      null,        // maxTopLevelChildren
      null,        // topLevelMaxExceededItem
      INLINE_IMAGES,
      null,        // no default prefix: an address that is not a picture is not made into one
      false,
    );
    renderers.set(c.scheme, r);
  }
  return r;
}

/** Where a node sits in the tree, not a counter. Two parses of almost the same
 *  text agree on almost every key, which is the whole point. */
function keyTree(nodes: any[], path: string): any[] {
  for (let i = 0; i < nodes.length; i++) {
    const n = nodes[i];
    n.key = `${path}${i}${n.type}`;
    if (n.children?.length) keyTree(n.children, `${n.key}.`);
  }
  return nodes;
}

/** What the daemon leaves where a key was pasted (`daemon/divan/
 *  secrets.py`): the family, the keychain item and the command to read it. The
 *  agent needs that; the person reading needs only to see that a key was there
 *  and is safe, so the screen says `🔒 OpenAI key`. */
const SECRET = /\[secret ([a-z]+) rac-secret-[a-z]+-[0-9a-f]{8}( — not saved)?[^\]]*\]/g;
const SECRET_NAME: Record<string, string> = {
  get openai() { return tl('secOpenai'); }, get anthropic() { return tl('secAnthropic'); }, get github() { return tl('secGithub'); }, get aws() { return tl('secAws'); },
  get google() { return tl('secGoogle'); }, get stripe() { return tl('secStripe'); }, get resend() { return tl('secResend'); }, get posthog() { return tl('secPosthog'); },
  get sentry() { return tl('secSentry'); }, get slack() { return tl('secSlack'); }, get telegram() { return tl('secTelegram'); }, get jwt() { return tl('secJwt'); },
  get pem() { return tl('secPem'); }, get secret() { return tl('secSecret'); }, get password() { return tl('secPassword'); }, get apppassword() { return tl('secAppPassword'); },
};
const secretLabel = (kind: string, unsaved?: string) =>
  `🔒 ${SECRET_NAME[kind] ?? kind}${unsaved ? tl('secNotSaved') : ''}`;

/** A user's own message, with each placeholder as a chip inside the text. */
function withSecrets(text: string, c: Palette): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(SECRET)) {
    if (m.index! > last) out.push(text.slice(last, m.index));
    out.push(<Text key={m.index} style={{ backgroundColor: c.fill, color: m[2] ? c.danger : c.text2, fontSize: 15 }}>
      {` ${secretLabel(m[1], m[2])} `}</Text>);
    last = m.index! + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function renderMarkdown(src: string, c: Palette, chatId?: string, sentAt?: number) {
  src = shareMarkdown(src, chatId, sentAt);
  // An answer that repeats a placeholder shows it the same way, as inline code.
  src = src.replace(SECRET, (_m, kind, unsaved) => `\`${secretLabel(kind, unsaved)}\``);
  // Which fences were closed is known only here, on the tokens; the fence
  // rule reads it off the node (`markClosedFences`).
  let tokens = markClosedFences(stringToTokens(src, MD as any) as any[]) as any;
  tokens = (cleanupTokens as any)(tokens);
  tokens = (groupTextTokens as any)(tokens);
  tokens = (omitListItemParagraph as any)(tokens);
  const ast = keyTree(tokensToAST(tokens) as any[], '');
  // `render()` keys the root with a fresh id too; pin it, or the one key that
  // matters most changes on every token.
  return rendererFor(c).renderNode({ type: 'body', key: 'md', children: ast }, [], true);
}

/** The agent names a file by writing its path into the message as a Markdown
 *  image or link; the daemon lifts it into `attachments` (see attachments.py).
 *  Once it is shown as a picture or a chip, the path in the text is noise —
 *  an image reference goes entirely, a link keeps its label. */
function stripLocalRefs(text: string, atts: Attachment[]): string {
  if (!atts.length) return text;
  const paths = new Set(atts.map((a) => a.path));
  const out = text.replace(/!?\[([^\]\n]*)\]\(\s*(?:<([^>\n]+)>|((?:file:\/\/)?[^)\s]+))\s*\)/g, (m, label, angled, bare) => {
    const raw = (angled || bare || '').replace(/^file:\/\//, '');
    if (!paths.has(raw)) return m;
    return m.startsWith('!') ? '' : label;
  });
  return out.replace(/\n{3,}/g, '\n\n').trim();
}

function AssistantAttachments({ items }: { items: Attachment[] }) {
  const images = items.filter((a) => a.kind === 'image');
  const videos = items.filter((a) => a.kind === 'video');
  const voices = items.filter((a) => a.kind === 'audio');
  const files = items.filter((a) => !images.includes(a) && !videos.includes(a) && !voices.includes(a));
  return (
    <View style={{ alignItems: 'flex-start', gap: 6, marginBottom: 9 }}>
      {images.length > 0 && <ImageGroup items={images} align="left" group={[...images, ...videos]} />}
      {videos.map((v) => <VideoBubble key={v.path} item={v} group={[...images, ...videos]} />)}
      {voices.map((v) => <VoiceBubble key={v.path} item={v} sent />)}
      {files.map((f) => <FileChip key={f.path} item={f} openable />)}
    </View>
  );
}

const BROWSER_COMPLETE = '::browser-complete';

function browserTitle(attrs: string): string {
  const dq = attrs.match(/(?:^|[\s,{])title\s*=\s*"((?:\\.|[^"\\])*)"/);
  const sq = !dq ? attrs.match(/(?:^|[\s,{])title\s*=\s*'((?:\\.|[^'\\])*)'/) : null;
  const uq = !dq && !sq ? attrs.match(/(?:^|[\s,{])title\s*=\s*([^\s"',{}]+)/) : null;
  const raw = dq ? dq[1] : sq ? sq[1] : uq ? uq[1] : '';
  if (!raw) return '';
  return raw.replace(/\\(.)/g, (_m, c: string) => (c === 'n' || c === 'r' || c === 't' ? ' ' : c)).replace(/\s+/g, ' ').trim();
}

function hasTrailingDirectivePrefix(text: string): boolean {
  const max = Math.min(text.length, BROWSER_COMPLETE.length - 1);
  for (let len = max; len >= 1; len--) {
    if (BROWSER_COMPLETE.startsWith(text.slice(text.length - len))) return true;
  }
  return false;
}

/** Codex's browser-completion control directive (`::browser-complete{title="…"}`)
 *  arrives in `text.delta` chunks and persists in `message.assistant`. Turn it
 *  into its human title outside code spans and fences, hold incomplete trailing
 *  prefixes back while streaming, and never let a standalone directive leave an
 *  empty completed answer. */
export function browserComplete(text: string, streaming = false, fallback = true): string {
  if (!text) return text;
  if (!text.includes('::br') && (!streaming || !hasTrailingDirectivePrefix(text))) return text;
  const n = text.length;
  let out = '';
  let saw = false;
  let i = 0;

  const dropEmptySpan = (end: number): number => {
    const lastNl = out.lastIndexOf('\n');
    const onlyBefore = /^[ \t]*$/.test(out.slice(lastNl + 1));
    let p = end;
    while (p < n && (text[p] === ' ' || text[p] === '\t')) p++;
    const onlyAfter = p === n || text[p] === '\n' || (text[p] === '\r' && text[p + 1] === '\n');
    if (onlyBefore && onlyAfter) {
      out = out.slice(0, lastNl + 1);
      if (p === n) {
        out = out.replace(/(?:\r?\n[ \t]*)+$/, '');
        return n;
      }
      let next = text[p] === '\r' ? p + 2 : p + 1;
      if (out.length === 0 || /\r?\n[ \t]*\r?\n$/.test(out)) {
        while (next < n) {
          let q = next;
          while (q < n && (text[q] === ' ' || text[q] === '\t')) q++;
          if (q === n) { out = out.replace(/(?:\r?\n[ \t]*)+$/, ''); return n; }
          if (text[q] === '\n') { next = q + 1; continue; }
          if (text[q] === '\r' && text[q + 1] === '\n') { next = q + 2; continue; }
          break;
        }
      } else {
        let q = next;
        while (q < n && (text[q] === ' ' || text[q] === '\t')) q++;
        if (q === n) { out = out.replace(/(?:\r?\n[ \t]*)+$/, ''); return n; }
      }
      return next;
    }
    if (onlyBefore) return p;
    if (onlyAfter) { out = out.replace(/[ \t]+$/, ''); return p; }
    return /[ \t]$/.test(out) && p > end ? p : end;
  };

  while (i < n) {
    if (i === 0 || text[i - 1] === '\n') {
      const nl = text.indexOf('\n', i);
      const lineEnd = nl === -1 ? n : nl;
      const line = text.slice(i, lineEnd).replace(/\r$/, '');
      const fence = line.match(/^[ \t]*(`{3,}|~{3,})(.*)$/);
      if (fence && (fence[1][0] === '~' || !fence[2].includes('`'))) {
        const marker = fence[1];
        const closeRe = new RegExp(`^[ \\t]*${marker[0]}{${marker.length},}[ \\t]*$`);
        let j = nl === -1 ? n : nl + 1;
        while (j < n) {
          const nextNl = text.indexOf('\n', j);
          const endJ = nextNl === -1 ? n : nextNl;
          const candidate = text.slice(j, endJ).replace(/\r$/, '');
          j = nextNl === -1 ? n : nextNl + 1;
          if (closeRe.test(candidate)) break;
        }
        out += text.slice(i, j);
        i = j;
        continue;
      }
    }
    if (text[i] === '`') {
      let ticks = 1;
      while (i + ticks < n && text[i + ticks] === '`') ticks++;
      let closeEnd = -1;
      let k = i + ticks;
      while (k < n) {
        if (text[k] === '\n') {
          let p = k + 1;
          while (p < n && (text[p] === ' ' || text[p] === '\t')) p++;
          if (p < n && (text[p] === '\n' || (text[p] === '\r' && text[p + 1] === '\n'))) break;
        }
        if (text[k] === '`') {
          let run = 1;
          while (k + run < n && text[k + run] === '`') run++;
          if (run === ticks) { closeEnd = k + run; break; }
          k += run;
          continue;
        }
        k++;
      }
      if (closeEnd !== -1) { out += text.slice(i, closeEnd); i = closeEnd; continue; }
      if (streaming && text.indexOf('\n', i + ticks) === -1) { out += text.slice(i, n); break; }
      out += text.slice(i, i + ticks);
      i += ticks;
      continue;
    }
    if (text[i] === ':') {
      if (streaming && n - i < BROWSER_COMPLETE.length && BROWSER_COMPLETE.startsWith(text.slice(i))) {
        i = dropEmptySpan(n);
        break;
      }
      const full = text.startsWith(BROWSER_COMPLETE, i)
        && (i + BROWSER_COMPLETE.length === n || !/[A-Za-z0-9_-]/.test(text[i + BROWSER_COMPLETE.length]));
      let headEnd = full ? i + BROWSER_COMPLETE.length : -1;
      if (!full && text.startsWith('::br', i) && (i === 0 || !/[A-Za-z0-9_]/.test(text[i - 1]))) {
        let m = 4;
        while (i + m < n && m < BROWSER_COMPLETE.length && text[i + m] === BROWSER_COMPLETE[m]) m++;
        if (i + m === n || !/[A-Za-z0-9_-]/.test(text[i + m])) headEnd = i + m;
      }
      if (headEnd !== -1) {
        if (full && headEnd === n && streaming) {
          i = dropEmptySpan(n);
          break;
        }
        saw = true;
        let end = headEnd;
        let title = '';
        let pending = false;
        if (headEnd < n && text[headEnd] === '{') {
          let lineEnd = headEnd + 1;
          while (lineEnd < n && text[lineEnd] !== '\n' && text[lineEnd] !== '\r') lineEnd++;
          let quote: '"' | "'" | null = null;
          let close = -1;
          for (let k = headEnd + 1; k < lineEnd; k++) {
            const ch = text[k];
            if (quote) {
              if (ch === '\\' && k + 1 < lineEnd) { k++; continue; }
              if (ch === quote) quote = null;
            } else if (ch === '"' || ch === "'") {
              quote = ch;
            } else if (ch === '}') {
              close = k;
              break;
            } else if (ch === '{') {
              break;
            }
          }
          if (close !== -1) {
            title = browserTitle(text.slice(headEnd + 1, close));
            end = close + 1;
          } else if (streaming && lineEnd === n) {
            pending = true;
            end = n;
          } else {
            const nested = text.indexOf('{', headEnd + 1);
            const bound = nested !== -1 && nested < lineEnd ? nested : lineEnd;
            const rawClose = text.indexOf('}', headEnd + 1);
            if (rawClose !== -1 && rawClose < bound) {
              title = browserTitle(text.slice(headEnd + 1, rawClose));
              end = rawClose + 1;
            } else {
              const rest = text.slice(headEnd + 1, bound);
              const attrs = rest.match(/^\s*[A-Za-z_-]+\s*=\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s"',{}]+)(?:\s+[A-Za-z_-]+\s*=\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s"',{}]+))*/);
              if (attrs) {
                title = browserTitle(attrs[0]);
                const after = rest.slice(attrs[0].length);
                end = /^\s*[A-Za-z_-]+\s*=\s*(?:["'][^"']*)?$/.test(after) || /^\s+$/.test(after)
                  ? bound : headEnd + 1 + attrs[0].length;
              } else if (/^\s*(?:[A-Za-z_-]+(?:\s*=\s*(?:["'][^"']*)?)?)?$/.test(rest)) {
                end = bound;
              } else {
                end = headEnd + 1;
              }
            }
          }
        }
        if (title && !pending) {
          const prev = out.length > 0 ? out[out.length - 1] : '';
          if (prev && !/[\s([{"']/.test(prev)) out += ' ';
          out += title;
          const next = end < n ? text[end] : '';
          if (next && /[A-Za-z0-9([`"]/.test(next)) out += ' ';
          i = end;
        } else {
          i = dropEmptySpan(end);
        }
        continue;
      }
    }
    out += text[i];
    i++;
  }
  if (saw && !streaming && fallback && out.trim() === '') return tl('trCompleted');
  return out;
}

export const AssistantText = React.memo(function AssistantText({ text, streaming, attachments, chatId, sentAt }: { text: string; streaming?: boolean; attachments?: Attachment[]; chatId?: string; sentAt?: number }) {
  const c = useColors();
  const atts = attachments ?? [];
  const body = browserComplete(stripLocalRefs(text, atts), !!streaming, !atts.length);
  return (
    <View style={{ maxWidth: '94%', marginBottom: -9 }}>
      {!!body && renderMarkdown(body + (streaming ? ' ▍' : ''), c, chatId, sentAt)}
      {atts.length > 0 && <AssistantAttachments items={atts} />}
      {/* The answer is still being written. */}
      {streaming && <AgentOrb state={ORB_WRITING} style={{ marginTop: 6, marginBottom: 9 }} />}
    </View>
  );
});

const HOME = /\/Users\/[^/\s'"]+|\/home\/[^/\s'"]+|C:\\Users\\[^\\\s'"]+/gi;

/** A home directory eats the half of a one-line summary that carried meaning,
 *  and the account name is nobody's business on a screen held up to a room.
 *  Display only — the command that runs is untouched. */
function tildeAll(text: string): string {
  return text.replace(HOME, '~');
}

/** `~/…/webhooks/handler.ts`: a path is identified by its tail. */
function shortPath(p: string): string {
  const t = tildeAll(p);
  const parts = t.split('/');
  return parts.length > 3 ? `${parts[0]}/…/${parts.slice(-2).join('/')}` : t;
}

/** A file inside the chat's own folder, named from there. One outside it is
 *  named by its tail, or with `whole` in full: where a permission is asked
 *  for, which folder it is in is the question. */
function relPath(p: string, cwd?: string, whole = false): string {
  const base = (cwd ?? '').replace(/[\/]+$/, '');
  if (base && p.startsWith(base + '/')) return p.slice(base.length + 1);
  return whole ? tildeAll(p) : shortPath(p);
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
  if (tool === 'Bash') return tildeAll(firstText(input, ['command']));
  const file = firstText(input, ['file_path', 'path']);
  if (file) return shortPath(file);
  return tildeAll(firstText(input, ['pattern', 'url', 'query', 'description', 'prompt']));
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
              {tildeAll(compactJson(input)).slice(0, 1500)}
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
          <Text mono numberOfLines={3} style={{ fontSize: 12, color: c.muted }}>{tildeAll(preview)}</Text>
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
          : <AskedFor text={tildeAll(askedFor(tool, input, preview))} />}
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
