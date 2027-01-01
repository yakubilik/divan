import React, { useState } from 'react';
import { Pressable, View } from 'react-native';
import { useColors } from '../theme';
import { fileUrl, useT, type Attachment } from '../store';
import { ImageGroup } from './media';
import { Icon, Text } from './ui';
import { imageSource, safeUrl, siteOf } from '../widgets';

/** What every widget card (`widget.tsx`) is built from. */

/** The frame every card is drawn in: the transcript's own card. */
export function Frame({ children, pad = 14, gap = 10 }: { children: React.ReactNode; pad?: number; gap?: number }) {
  const c = useColors();
  return (
    <View style={{ backgroundColor: c.card, borderWidth: 1, borderColor: c.line, borderRadius: 14,
                   padding: pad, gap, overflow: 'hidden' }}>
      {children}
    </View>
  );
}

export function Title({ children, size = 16 }: { children: React.ReactNode; size?: number }) {
  return <Text style={{ fontSize: size, fontWeight: '600' }}>{children}</Text>;
}

export function Muted({ children, size = 13, lines }: { children: React.ReactNode; size?: number; lines?: number }) {
  const c = useColors();
  return <Text numberOfLines={lines} style={{ fontSize: size, lineHeight: size * 1.4, color: c.muted }}>{children}</Text>;
}

/** A quiet button inside a card: an outline, an optional icon, a label. */
export function CardButton({ title, icon, onPress, primary, disabled }: {
  title: string; icon?: string; onPress: () => void; primary?: boolean; disabled?: boolean;
}) {
  const c = useColors();
  return (
    <Pressable onPress={onPress} disabled={disabled} accessibilityRole="button"
      style={({ pressed }) => [{ flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6,
        paddingVertical: 9, paddingHorizontal: 14, borderRadius: 10 },
        primary ? { backgroundColor: c.ink } : { borderWidth: 1, borderColor: c.lineStrong },
        disabled && { opacity: 0.4 }, pressed && { opacity: 0.7 }]}>
      {icon && <Icon name={icon} size={16} color={primary ? c.onInk : c.ink} />}
      <Text style={{ fontSize: 14, fontWeight: '600', color: primary ? c.onInk : c.ink }}>{title}</Text>
    </Pressable>
  );
}

function urlFileName(url: string): string {
  try {
    const seg = decodeURIComponent(new URL(url).pathname.split('/').pop() || '');
    return seg || url;
  } catch {
    return url;
  }
}

/** Pictures named by a path on the computer, or by a remote url the person has
 *  asked to load (`allowed`), through the chat's own photo bubbles. */
export function asImages(list: { src: string; caption?: string }[], allowed?: ReadonlySet<string>): Attachment[] {
  const out: Attachment[] = [];
  for (const x of list) {
    const remote = safeUrl(x.src);
    const uri = remote ? (allowed?.has(remote) ? remote : null) : imageSource(x.src, fileUrl);
    if (!uri) continue;
    out.push({
      kind: 'image',
      path: remote ? '' : x.src,
      name: x.caption || (remote ? urlFileName(remote) : x.src),
      localUri: uri,
    });
  }
  return out;
}

/** Widget pictures: files from the paired computer load straight away; remote
 *  http(s) pictures show their host and load only when tapped. */
export function WidgetImages({ list }: { list: { src: string; caption?: string }[] }) {
  const c = useColors();
  const T = useT();
  const [allowed, setAllowed] = useState<Set<string>>(() => new Set());
  const shown = asImages(list, allowed);
  const pending = list
    .map((x) => ({ caption: x.caption, remote: safeUrl(x.src) }))
    .filter((x): x is { caption: string | undefined; remote: string } => !!x.remote && !allowed.has(x.remote));
  if (!shown.length && !pending.length) return null;
  return (
    <View style={{ alignItems: 'flex-start', gap: 6 }}>
      {shown.length > 0 && <ImageGroup items={shown} align="left" />}
      {pending.map((p, i) => {
        const host = siteOf(p.remote);
        return (
          <Pressable key={`${p.remote}:${i}`} testID="remote-image-load" accessibilityRole="button"
            accessibilityLabel={T('mdPhotoNamed', { name: host })}
            onPress={() => setAllowed((cur) => new Set(cur).add(p.remote))}
            style={({ pressed }) => [{ flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 10, paddingHorizontal: 12,
              borderRadius: 12, borderWidth: 1, borderColor: c.line, backgroundColor: c.fill, maxWidth: 250 },
              pressed && { opacity: 0.7 }]}>
            <Icon name="photo_library" size={18} color={c.muted} />
            <Text mono numberOfLines={1} style={{ fontSize: 12.5, color: c.text2, flexShrink: 1 }}>{host}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

