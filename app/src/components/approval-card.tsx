/** Permission, edit, structured-question, and money approval cards for the
 *  chat transcript. */
import React, { useRef, useState } from 'react';
import { Pressable, View } from 'react-native';
import * as Haptics from 'expo-haptics';
import { structuredInput, type ApprovalResponse } from '../approval-input';
import { ApprovalForm } from './approval-form';
import { isMoney, marked, moneyWhy } from '../money';
import { em, useColors } from '../theme';
import { useT } from '../store';
import { Icon, Text } from './ui';
import { shortPath, tilde } from '../transcript';
import { compactJson, DiffLines } from './tool-card';

/** A file inside the chat's own folder, named from there. One outside it is
 *  named by its tail, or with `whole` in full: where a permission is asked
 *  for, which folder it is in is the question. */
function relPath(p: string, cwd?: string, whole = false): string {
  const base = (cwd ?? '').replace(/[\/]+$/, '');
  if (base && p.startsWith(base + '/')) return p.slice(base.length + 1);
  return whole ? tilde(p) : shortPath(p);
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

/** Text with its amounts of money (and, with `stars`, any `**` run) picked out in amber. */
function Marked({ text, stars }: { text: string; stars?: boolean }) {
  const c = useColors();
  return <>{marked(text, stars).map((p, i) => p.hot
    ? <Text key={i} style={{ backgroundColor: c.warnBg, color: c.warn, fontWeight: '600' }}>{p.text}</Text>
    : <Text key={i}>{p.text}</Text>)}</>;
}

export function ApprovalCard({ tool, input, structured, preview, danger, decision, why, onDecide, cwd, reason }: {
  tool: string; input?: any; structured?: boolean; preview: string; danger: boolean; decision: string | null; why?: string | null; cwd?: string; reason?: string | null;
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
  const sending = useRef(false);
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

  if (structuredInput(input, structured)) return <View style={{ backgroundColor: c.card, borderWidth: 1, borderColor: c.lineStrong, borderRadius: 14, padding: 12, gap: 10 }}>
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
