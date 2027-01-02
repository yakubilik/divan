import React, { useState } from 'react';
import { Pressable, View } from 'react-native';
import { useColors } from '../theme';
import { fileUrl, useT, type Attachment } from '../store';
import { Icon, Text } from './ui';
import { imageSource, isRemoteImage, remoteImageHost, safeUrl } from '../widgets';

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

/** A card's pictures that are kept on other sites are fetched from there only
 *  once somebody asks: until then each is a tile naming its site, and tapping
 *  a tile or the button under the card loads them. Pictures on the computer
 *  load at once. */
export function usePictures(sources: unknown[]) {
  const [allowedHosts, setAllowedHosts] = useState<ReadonlySet<string>>(() => new Set());
  const [allowedUrls, setAllowedUrls] = useState<ReadonlySet<string>>(() => new Set());
  const isAllowed = (src: string) => {
    const clean = safeUrl(src);
    if (!clean) return false;
    return allowedUrls.has(clean) || allowedHosts.has(remoteImageHost(clean));
  };
  const remotes = sources.filter(isRemoteImage);
  const pending = remotes.filter((s) => !isAllowed(s));
  const hosts = [...new Set(pending.map(remoteImageHost))];
  const allowed = new Set(remotes.map((s) => safeUrl(s)).filter((u): u is string => !!u && isAllowed(u)));
  return {
    shown: pending.length === 0,
    hosts,
    allowed,
    isAllowed,
    allow: (src: string) => {
      const clean = safeUrl(src);
      if (clean) setAllowedUrls((cur) => new Set(cur).add(clean));
    },
    show: () => setAllowedHosts((cur) => {
      const next = new Set(cur);
      for (const h of hosts) next.add(h);
      return next;
    }),
  };
}

/** Where a held picture stands, the size it would be drawn at. */
export function HeldPicture({ src, width = 220, height = 148, radius = 12, named = true, compact = false, onPress }: {
  src: string; width?: number; height?: number; radius?: number; named?: boolean; compact?: boolean; onPress?: () => void;
}) {
  const c = useColors();
  const T = useT();
  const site = remoteImageHost(src);
  const small = compact || width <= 64;
  const body = (
    <>
      <Icon name="photo_library" size={small ? 16 : 18} color={c.muted} />
      {named && (
        <Text mono={small} numberOfLines={small ? 1 : 2}
          style={{ fontSize: small ? 9 : 11.5, color: small ? c.faint : c.muted, maxWidth: '100%', textAlign: 'center' }}>
          {site}
        </Text>
      )}
    </>
  );
  const boxStyle = {
    width, height, borderRadius: radius, padding: small ? 4 : 8, alignItems: 'center' as const,
    justifyContent: 'center' as const, gap: small ? 2 : 4, backgroundColor: c.fill,
    borderWidth: 1, borderColor: c.line, overflow: 'hidden' as const,
  };
  if (onPress) {
    return (
      <View testID={`picture-held-${site}`}>
        <Pressable testID="remote-image-load" accessibilityRole="button"
          accessibilityLabel={T('mdPhotoNamed', { name: site })} onPress={onPress}
          style={({ pressed }) => [boxStyle, pressed && { opacity: 0.7 }]}>
          {body}
        </Pressable>
      </View>
    );
  }
  return (
    <View testID={`picture-held-${site}`} accessibilityRole="image" accessibilityLabel={site} style={boxStyle}>
      {body}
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
 *  `allowRemote` allows it, through the chat's own photo bubbles. */
export function asImages(
  list: { src: string; caption?: string }[],
  allowRemote: boolean | ReadonlySet<string> = false,
): Attachment[] {
  const out: Attachment[] = [];
  for (const x of list) {
    const remote = safeUrl(x.src);
    const allow = typeof allowRemote === 'boolean' ? allowRemote : !!(remote && allowRemote.has(remote));
    const uri = imageSource(x.src, fileUrl, allow);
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
