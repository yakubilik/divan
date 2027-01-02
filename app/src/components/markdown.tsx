/** Markdown rendering for assistant answers and ticket reports, with streaming
 *  AST keys, code and Mermaid fences, deferred remote images, and secret
 *  placeholder chips. */
import React, { useState } from 'react';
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
import { browserComplete } from '../browser-complete';
import { family, useColors, type Palette } from '../theme';
import { brandChanges } from '../brand';
import { t as tl } from '../i18n';
import { Icon, SelectableText, Text } from './ui';
import { AgentOrb } from './orb';
import { ORB_WRITING } from '../orb';
import { FileChip, ImageGroup, VideoBubble, VoiceBubble } from './media';
import { CodeBlock } from './code';
import { SecretChip } from './secret-chip';
import { parseShareUrl, shareMarkdown } from '../secret-share';
import { Diagram } from './diagram';
import { fenceLang, fenceView, markClosedFences } from '../mermaid';
import type { Attachment } from '../store';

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
export function withSecrets(text: string, c: Palette): React.ReactNode[] {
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
