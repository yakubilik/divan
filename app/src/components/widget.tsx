import React, { useState } from 'react';
import { Image, Linking, Pressable, ScrollView, View } from 'react-native';
import * as Clipboard from 'expo-clipboard';
import { useColors } from '../theme';
import { fileUrl, useT } from '../store';
import { locale } from '../i18n';
import { Icon, Segmented, SelectableText, Text } from './ui';
import { ImageGroup } from './media';
import { asImages, CardButton, Frame, HeldPicture, Muted, ShowPictures, Title, usePictures } from './widget-kit';
import { ChartCard } from './widget-chart';
import { QuizCard } from './widget-quiz';
import { RecipeCard } from './widget-recipe';
import {
  composeUrl, draftText, imageSource, isRemoteImage, mapsUrl, numberText, whenText, optionsAnswer, safeUrl, siteOf, skyOf, SKY_GLYPH, widgetOf,
} from '../widgets';

/** A card that throws while it is drawn is the tool row it would otherwise
 *  have been (`fallback`), not a chat screen that stopped. */
export class CardBoundary extends React.Component<{ fallback: React.ReactNode; children: React.ReactNode }, { broken: boolean }> {
  state = { broken: false };
  static getDerivedStateFromError() { return { broken: true }; }
  componentDidCatch(e: unknown) { if (__DEV__) console.warn('widget card failed', e); }
  render() { return this.state.broken ? this.props.fallback : this.props.children; }
}

/** A widget tool call, drawn as its card (`src/widgets.ts` says which calls
 *  are cards). `onSend` sends a message as the person: an options card's tap. */
export function Widget({ id, tool, input, shown, answer, onSend }: {
  id?: string; tool: string; input: any; shown: boolean;
  /** An options card's answer: the person's next message, undefined while there is none. */
  answer?: string | null; onSend?: (text: string) => Promise<unknown> | void;
}) {
  switch (widgetOf(tool, input, shown)) {
    case 'chart_display_v0': return <ChartCard input={input} />;
    case 'quiz_display_v0': return <QuizCard input={input} />;
    case 'recipe_display_v0': return <RecipeCard input={input} cardKey={id} />;
    case 'message_compose_v1': return <ComposeCard input={input} />;
    case 'weather_display_v0': return <WeatherCard input={input} />;
    case 'link_preview_display_v0': return <LinksCard input={input} />;
    case 'step_card_display_v0': return <StepsCard input={input} />;
    case 'options_card_display_v0': return <OptionsCard input={input} answer={answer} onSend={onSend} />;
    case 'comparison_card_display_v0': return <ComparisonCard input={input} />;
    case 'itinerary_display_v0': return <ItineraryCard input={input} />;
    case 'places_list_display_v0': return <PlacesCard input={input} />;
    case 'image_display_v0': return <ImagesCard input={input} />;
    case 'translation_display_v0': return <TranslationCard input={input} />;
    default: return null;
  }
}

const open = (url: string) => { void Linking.openURL(url).catch(() => {}); };

function ComposeCard({ input }: { input: any }) {
  const T = useT();
  const c = useColors();
  const drafts = [{ label: T('wgDraft'), subject: input.subject, body: input.body },
                  ...(input.variants ?? []).filter((v: any) => v?.label && v?.body)];
  const [at, setAt] = useState(0);
  const [copied, setCopied] = useState(false);
  const d = { ...input, subject: drafts[at].subject ?? input.subject, body: drafts[at].body };
  const text = input.kind === 'text';
  const field = (label: string, value?: string) => !!value && (
    <View style={{ flexDirection: 'row', gap: 8, paddingVertical: 7, borderBottomWidth: 1, borderBottomColor: c.line }}>
      <Text style={{ fontSize: 13, color: c.faint, width: 56 }}>{label}</Text>
      <Text style={{ fontSize: 13, flex: 1 }}>{value}</Text>
    </View>
  );
  return (
    <Frame>
      {drafts.length > 1 && <Segmented options={drafts.map((_, i) => String(i))} value={String(at)}
        onChange={(v) => setAt(Number(v))} labels={Object.fromEntries(drafts.map((x, i) => [String(i), x.label]))} />}
      <View>
        {field(T('wgTo'), (input.to ?? []).join(', '))}
        {field(T('wgCc'), (input.cc ?? []).join(', '))}
        {!text && field(T('wgSubject'), d.subject)}
      </View>
      <SelectableText style={{ fontSize: 15, lineHeight: 22 }}>{d.body}</SelectableText>
      <View style={{ flexDirection: 'row', gap: 8 }}>
        <CardButton icon={copied ? 'check' : 'content_copy'} title={copied ? T('copied') : T('wgCopy')}
          onPress={() => { void Clipboard.setStringAsync(draftText(text ? { body: d.body } : d)); setCopied(true); setTimeout(() => setCopied(false), 1400); }} />
        <CardButton icon="open_in_new" title={text ? T('wgOpenMessages') : T('wgOpenMail')} primary
          onPress={() => open(composeUrl(d))} />
      </View>
    </Frame>
  );
}

function sky(code?: number): string {
  const s = skyOf(code);
  return s ? SKY_GLYPH[s] : '';
}

function WeatherCard({ input }: { input: any }) {
  const T = useT();
  const c = useColors();
  const u = input.units === 'F' ? '°F' : '°';
  const deg = (v?: number) => (typeof v === 'number' ? `${Math.round(v)}${u}` : '');
  const now = input.current;
  return (
    <Frame>
      <Muted>{input.location}</Muted>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12 }}>
        <Text style={{ fontSize: 44, fontWeight: '300' }}>{deg(now.temp)}</Text>
        <View style={{ flex: 1 }}>
          <Text style={{ fontSize: 15 }}>{[sky(now.code), now.condition].filter(Boolean).join('  ')}</Text>
          {(now.high != null || now.low != null) && <Muted>{T('wgHighLow', { h: deg(now.high), l: deg(now.low) })}</Muted>}
          {now.feels_like != null && <Muted>{T('wgFeels', { t: deg(now.feels_like) })}</Muted>}
        </View>
      </View>
      {!!input.hourly?.length && (
        <ScrollView horizontal showsHorizontalScrollIndicator={false}
          style={{ borderTopWidth: 1, borderTopColor: c.line }}>
          <View style={{ flexDirection: 'row', gap: 18, paddingVertical: 8 }}>
            {input.hourly.map((h: any, i: number) => (
              <View key={i} style={{ alignItems: 'center', gap: 4 }}>
                <Text style={{ fontSize: 12, color: c.muted }}>{whenText(h.time, locale(), 'time')}</Text>
                <Text style={{ fontSize: 16 }}>{sky(h.code) || ' '}</Text>
                <Text style={{ fontSize: 13, fontWeight: '600' }}>{deg(h.temp)}</Text>
              </View>
            ))}
          </View>
        </ScrollView>
      )}
      {(input.daily ?? []).map((d: any, i: number) => (
        <View key={i} style={{ flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 4,
                               borderTopWidth: 1, borderTopColor: c.line }}>
          <Text style={{ fontSize: 14, flex: 1 }}>{whenText(d.day, locale(), 'day')}</Text>
          <Text style={{ fontSize: 16, width: 24, textAlign: 'center' }}>{sky(d.code)}</Text>
          <Text style={{ fontSize: 13, color: c.muted, width: 40, textAlign: 'right' }}>{deg(d.low)}</Text>
          <Text style={{ fontSize: 13, fontWeight: '600', width: 40, textAlign: 'right' }}>{deg(d.high)}</Text>
        </View>
      ))}
    </Frame>
  );
}

function LinksCard({ input }: { input: any }) {
  const c = useColors();
  const pictures = usePictures(input.links.map((l: any) => safeUrl(l.image)));
  return (
    <View style={{ gap: 8 }}>
      {input.links.map((l: any, i: number) => {
        const url = safeUrl(l.url);
        const remoteImage = safeUrl(l.image);
        const imageSrc = typeof l.image === 'string'
          ? imageSource(l.image, fileUrl, !!remoteImage && pictures.isAllowed(remoteImage))
          : null;
        return (
        <Pressable key={i} disabled={!url} onPress={() => url && open(url)} accessibilityRole={url ? 'link' : undefined}
          style={({ pressed }) => [{ flexDirection: 'row', gap: 12, padding: 12, backgroundColor: c.card,
            borderWidth: 1, borderColor: c.line, borderRadius: 14 }, pressed && { opacity: 0.7 }]}>
          {imageSrc ? (
            <Image source={{ uri: imageSrc }} style={{ width: 56, height: 56, borderRadius: 8, backgroundColor: c.fill }} />
          ) : remoteImage ? (
            <HeldPicture src={remoteImage} width={56} height={56} radius={8} compact
              onPress={() => pictures.allow(remoteImage)} />
          ) : null}
          <View style={{ flex: 1, gap: 2 }}>
            <Text numberOfLines={2} style={{ fontSize: 14, fontWeight: '600' }}>{l.title || l.url}</Text>
            {!!l.description && <Muted lines={2}>{l.description}</Muted>}
            <Text numberOfLines={1} style={{ fontSize: 12, color: c.faint }}>{l.site || siteOf(l.url)}</Text>
          </View>
          {!!url && <Icon name="open_in_new" size={16} color={c.faint} />}
        </Pressable>
        );
      })}
      {!pictures.shown && <ShowPictures hosts={pictures.hosts} onShow={pictures.show} />}
    </View>
  );
}

/** How many steps a step card shows before "View all". */
const FOLDED_STEPS = 3;

function Numbered({ n, children }: { n: number; children: React.ReactNode }) {
  const c = useColors();
  return (
    <View style={{ flexDirection: 'row', gap: 10 }}>
      <View style={{ width: 22, height: 22, borderRadius: 11, backgroundColor: c.fill, alignItems: 'center', justifyContent: 'center' }}>
        <Text style={{ fontSize: 12, fontWeight: '600' }}>{n}</Text>
      </View>
      <View style={{ flex: 1, gap: 2 }}>{children}</View>
    </View>
  );
}

function StepsCard({ input }: { input: any }) {
  const T = useT();
  const [all, setAll] = useState(false);
  const steps: any[] = input.steps;
  const shown = all ? steps : steps.slice(0, FOLDED_STEPS);
  return (
    <Frame gap={12}>
      {!!input.title && <Title>{input.title}</Title>}
      {shown.map((s, i) => (
        <Numbered key={i} n={i + 1}>
          <Text style={{ fontSize: 15, fontWeight: '500' }}>{s.title}</Text>
          {!!s.detail && <Muted>{s.detail}</Muted>}
        </Numbered>
      ))}
      {steps.length > FOLDED_STEPS && (
        <CardButton title={all ? T('wgShowLess') : T('wgViewAll', { n: steps.length })} onPress={() => setAll(!all)} />
      )}
    </Frame>
  );
}

/** Choices to tap. What was chosen is read from the conversation (`answer`),
 *  so a card scrolled back to, or opened after a reload, is not open again;
 *  between the tap and the message showing up it is held by `sending`. */
export function OptionsCard({ input, answer, onSend }: {
  input: any; answer?: string | null; onSend?: (text: string) => Promise<unknown> | void;
}) {
  const c = useColors();
  const [sending, setSending] = useState<number | null>(null);
  const said = optionsAnswer(input.options, answer);
  const picked = said.open ? sending : said.picked < 0 ? null : said.picked;
  const closed = !said.open || sending != null || !onSend;
  const tap = (i: number) => {
    if (closed) return;
    setSending(i);
    // Taken back if the send failed (the screen says why): the card is open again.
    Promise.resolve(onSend?.(input.options[i].label)).catch(() => setSending(null));
  };
  return (
    <Frame gap={8}>
      {!!input.question && <Title size={15}>{input.question}</Title>}
      {input.options.map((o: any, i: number) => (
        <Pressable key={i} disabled={closed} accessibilityRole="button" testID={`option-${i}`}
          onPress={() => tap(i)}
          style={({ pressed }) => [{ flexDirection: 'row', alignItems: 'center', gap: 10, padding: 12, borderRadius: 10,
            borderWidth: 1, borderColor: picked === i ? c.ink : c.line },
            closed && picked !== i && { opacity: 0.45 }, pressed && { backgroundColor: c.fill }]}>
          <View style={{ flex: 1, gap: 2 }}>
            <Text style={{ fontSize: 15, fontWeight: '500' }}>{o.label}</Text>
            {!!o.description && <Muted>{o.description}</Muted>}
          </View>
          <Icon name={picked === i ? 'check' : 'chevron_right'} size={18} color={picked === i ? c.ink : c.faint} />
        </Pressable>
      ))}
    </Frame>
  );
}

function ComparisonCard({ input }: { input: any }) {
  const T = useT();
  const c = useColors();
  const W = 128;
  const cell = (k: string | number, body: React.ReactNode, on?: boolean, head?: boolean) => (
    <View key={k} style={{ width: W, paddingVertical: 8, paddingHorizontal: 10,
                           backgroundColor: on ? c.accentTint : undefined }}>
      {typeof body === 'string' ? <Text style={{ fontSize: 13, fontWeight: head ? '600' : '400' }}>{body}</Text> : body}
    </View>
  );
  return (
    <Frame pad={0} gap={0}>
      {!!input.title && <View style={{ padding: 14, paddingBottom: 4 }}><Title>{input.title}</Title></View>}
      <ScrollView horizontal showsHorizontalScrollIndicator={false}>
        <View>
          <View style={{ flexDirection: 'row', borderBottomWidth: 1, borderBottomColor: c.line }}>
            {cell('h', '')}
            {input.items.map((it: any, i: number) => cell(i, (
              <View style={{ gap: 3 }}>
                {input.pick === i && <Text style={{ fontSize: 10, fontWeight: '700', color: c.accentText }}>{T('wgPick').toLocaleUpperCase(locale())}</Text>}
                <Text style={{ fontSize: 14, fontWeight: '600' }}>{it.name}</Text>
              </View>
            ), input.pick === i))}
          </View>
          {input.criteria.map((cr: string, r: number) => (
            <View key={r} style={{ flexDirection: 'row', borderBottomWidth: r < input.criteria.length - 1 ? 1 : 0, borderBottomColor: c.line }}>
              {cell('h', <Text style={{ fontSize: 13, color: c.muted }}>{cr}</Text>)}
              {input.items.map((it: any, i: number) => cell(i, String(it.values[r] ?? ''), input.pick === i))}
            </View>
          ))}
        </View>
      </ScrollView>
    </Frame>
  );
}

function ItineraryCard({ input }: { input: any }) {
  const c = useColors();
  return (
    <Frame gap={14}>
      {!!input.title && <Title>{input.title}</Title>}
      {input.days.map((d: any, i: number) => (
        <View key={i} style={{ gap: 8 }}>
          <Text style={{ fontSize: 12, fontWeight: '700', letterSpacing: 0.6, color: c.muted }}>{whenText(d.label, locale(), 'date').toLocaleUpperCase(locale())}</Text>
          {d.items.map((x: any, j: number) => (
            <View key={j} style={{ flexDirection: 'row', gap: 10 }}>
              <Text mono style={{ fontSize: 12, color: c.faint, width: 48, paddingTop: 2 }}>{whenText(x.time, locale(), 'time')}</Text>
              <View style={{ flex: 1, gap: 1, borderLeftWidth: 2, borderLeftColor: c.line, paddingLeft: 10 }}>
                <Text style={{ fontSize: 15, fontWeight: '500' }}>{x.title}</Text>
                {!!x.place && <Muted>{x.place}</Muted>}
                {!!x.note && <Muted size={12}>{x.note}</Muted>}
              </View>
            </View>
          ))}
        </View>
      ))}
    </Frame>
  );
}

function PlacesCard({ input }: { input: any }) {
  const c = useColors();
  return (
    <Frame gap={0} pad={0}>
      {!!input.title && <View style={{ padding: 14, paddingBottom: 6 }}><Title>{input.title}</Title></View>}
      {input.places.map((p: any, i: number) => (
        <Pressable key={i} onPress={() => open(mapsUrl(p))} accessibilityRole="link"
          style={({ pressed }) => [{ flexDirection: 'row', alignItems: 'center', gap: 10, padding: 14,
            borderTopWidth: i || input.title ? 1 : 0, borderTopColor: c.line }, pressed && { backgroundColor: c.fill }]}>
          <View style={{ flex: 1, gap: 2 }}>
            <Text style={{ fontSize: 15, fontWeight: '600' }}>{p.name}
              {typeof p.rating === 'number' && <Text style={{ fontSize: 13, fontWeight: '400', color: c.muted }}>{`  ★ ${numberText(p.rating, locale())}`}</Text>}
            </Text>
            {!!p.address && <Muted lines={2}>{p.address}</Muted>}
            {!!p.note && <Muted size={12}>{p.note}</Muted>}
          </View>
          <Icon name="chevron_right" size={18} color={c.faint} />
        </Pressable>
      ))}
    </Frame>
  );
}

function ImagesCard({ input }: { input: any }) {
  const sources: string[] = input.images.map((x: any) => x.src);
  const pictures = usePictures(sources);
  const items = asImages(input.images, pictures.allowed);
  const held = sources.filter((src) => isRemoteImage(src) && !pictures.isAllowed(src));
  const captions = input.images.map((x: any) => x.caption).filter(Boolean);
  return (
    <View style={{ alignItems: 'flex-start', gap: 8 }}>
      {items.length > 0 && <ImageGroup items={items} align="left" />}
      {held.length > 0 && (
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
          {held.map((src: string, i: number) => (
            <HeldPicture key={`${src}-${i}`} src={src} width={220} height={148} radius={14}
              onPress={() => pictures.allow(src)} />
          ))}
        </View>
      )}
      {captions.length > 0 && <Muted>{captions.join(' · ')}</Muted>}
      {!pictures.shown && <ShowPictures hosts={pictures.hosts} onShow={pictures.show} />}
    </View>
  );
}

function TranslationCard({ input }: { input: any }) {
  const T = useT();
  const c = useColors();
  const [copied, setCopied] = useState(false);
  const lang = (s?: string) => !!s && <Text style={{ fontSize: 11, fontWeight: '700', letterSpacing: 0.6, color: c.faint }}>{s.toLocaleUpperCase(locale())}</Text>;
  return (
    <Frame>
      {lang(input.source_lang)}
      <SelectableText style={{ fontSize: 15, lineHeight: 22, color: c.text2 }}>{input.source_text}</SelectableText>
      <View style={{ height: 1, backgroundColor: c.line }} />
      {lang(input.target_lang)}
      <SelectableText style={{ fontSize: 18, lineHeight: 25, fontWeight: '500' }}>{input.translated_text}</SelectableText>
      {!!input.pronunciation && <Text style={{ fontSize: 13, fontStyle: 'italic', color: c.muted }}>{input.pronunciation}</Text>}
      {!!input.notes && <Muted>{input.notes}</Muted>}
      <View style={{ flexDirection: 'row' }}>
        <CardButton icon={copied ? 'check' : 'content_copy'} title={copied ? T('copied') : T('wgCopy')}
          onPress={() => { void Clipboard.setStringAsync(input.translated_text); setCopied(true); setTimeout(() => setCopied(false), 1400); }} />
      </View>
    </Frame>
  );
}
