/** Tool-call cards, folded tool runs, and line-diff previews for the chat
 *  transcript and ticket activity pages. */
import React, { useState } from 'react';
import { Pressable, View } from 'react-native';
import { em, useColors } from '../theme';
import { useStore, useT } from '../store';
import { Icon, Spinner, Text } from './ui';
import { AgentOrb } from './orb';
import { shortPath, tilde } from '../transcript';

/** A flat object the way a person writes it: one pair a line, braces hugging. */
export function compactJson(v: any): string {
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
export function DiffLines({ input, pad = 12, max = 8, more = false }: { input: any; pad?: number; max?: number; more?: boolean }) {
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
