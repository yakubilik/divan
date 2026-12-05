import React from 'react';
import { Pressable, View } from 'react-native';
import { useColors } from '../theme';
import { fileUrl, type Attachment } from '../store';
import { Icon, Text } from './ui';
import { imageSource } from '../widgets';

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

/** Pictures named by url or by a path on the computer, through the chat's own
 *  photo bubbles: the same loading, the same viewer. */
export function asImages(list: { src: string; caption?: string }[]): Attachment[] {
  return list.map((x) => ({ kind: 'image', path: x.src, name: x.caption || x.src,
                            localUri: imageSource(x.src, fileUrl) ?? undefined }))
    .filter((a) => !!a.localUri) as Attachment[];
}

