import React, { useState } from 'react';
import { Pressable, View } from 'react-native';
import { useColors } from '../theme';
import { fileUrl, useT, type Attachment } from '../store';
import { Icon, Text } from './ui';
import { imageSource, isRemoteImage, remoteImageHost } from '../widgets';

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

/** A card's pictures that are kept on other sites are fetched from there only
 *  once somebody asks: until then each is a tile naming its site, and one
 *  button under the card loads them. Pictures on the computer load at once. */
export function usePictures(sources: unknown[]) {
  const hosts = [...new Set(sources.filter(isRemoteImage).map(remoteImageHost))];
  const key = hosts.join(' ');
  const [asked, setAsked] = useState('');
  return { shown: !hosts.length || asked === key, hosts, show: () => setAsked(key) };
}

/** Where a held picture stands, the size it would be drawn at. */
export function HeldPicture({ src, width = 220, height = 148, radius = 12, named = true }: {
  src: string; width?: number; height?: number; radius?: number; named?: boolean;
}) {
  const c = useColors();
  const site = remoteImageHost(src);
  return (
    <View testID={`picture-held-${site}`} accessibilityRole="image" accessibilityLabel={site}
      style={{ width, height, borderRadius: radius, padding: 8, alignItems: 'center', justifyContent: 'center',
               gap: 4, backgroundColor: c.fill, borderWidth: 1, borderColor: c.line }}>
      <Icon name="photo_library" size={18} color={c.muted} />
      {named && <Text numberOfLines={2} style={{ fontSize: 11.5, color: c.muted, textAlign: 'center' }}>{site}</Text>}
    </View>
  );
}

export function ShowPictures({ hosts, onShow }: { hosts: string[]; onShow: () => void }) {
  const T = useT();
  return (
    <View style={{ flexDirection: 'row' }}>
      <CardButton icon="photo_library" title={T('wgShowPictures', { host: hosts.join(', ') })} onPress={onShow} />
    </View>
  );
}

/** Pictures named by a path on the computer, or by a remote url once
 *  `allowRemote` is true, through the chat's own photo bubbles. */
export function asImages(list: { src: string; caption?: string }[], allowRemote = false): Attachment[] {
  return list.map((x) => ({ kind: 'image', path: x.src, name: x.caption || x.src,
                            localUri: imageSource(x.src, fileUrl, allowRemote) ?? undefined }))
    .filter((a) => !!a.localUri) as Attachment[];
}

