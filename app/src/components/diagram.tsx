import { cacheKey, diagramSizes as drawn, diagramFailures as failed, NEGATIVE_CACHE_MS } from '../render-cache';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Modal, Pressable, StyleSheet, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { WebView, type WebViewProps } from 'react-native-webview';
import { useColors } from '../theme';
import { useStore, useT } from '../store';
import { DIAGRAM_ORIGINS, DIAGRAM_TIMEOUT_MS, diagramNavGuard, fitDiagram, readDiagramMessage } from '../mermaid';
import { mermaidPage } from '../mermaid-page';
import { CodeBlock } from './code';
import { Icon, Text } from './ui';

/** How tall a diagram's box is while it is being drawn, before the page has
 *  said how tall the drawing is. */
export const DIAGRAM_PLACEHOLDER_H = 180;

/** What each diagram came out as, by theme and source: a transcript scrolled
 *  back to a diagram (the list unmounts what is off screen) opens it at its
 *  height at once instead of growing it out of the placeholder again, and one
 *  that failed does not wait another five seconds to say so. The size kept is
 *  the drawing's own, so it holds at any width: what a bubble makes of it is
 *  worked out from the bubble (`fitDiagram`). */

/** A ```mermaid block, drawn: the bundled mermaid in a WebView of its own, as
 *  wide as the bubble and as tall as the drawing. A drawing wider than the
 *  bubble is shrunk to it, and a tap opens it full screen. Whatever goes wrong — the
 *  text is not a diagram mermaid knows, the page never answers — it is the
 *  code block it would have been, with one muted line over it. */
export function Diagram({ code }: { code: string }) {
  const c = useColors();
  // A new theme or a new text is a new drawing.
  return <DiagramView key={cacheKey(`${c.scheme}\n${code}`)} code={code} />;
}

/** The page in its WebView, shut: its own first load and nothing after it, no
 *  window, no link, no file. The chat's and the full-screen view's are the same
 *  but for `zoom`, which lets a finger move the drawing and pinch it. */
function Page({ html, zoom = false, ...rest }: { html: string; zoom?: boolean }
  & Pick<WebViewProps, 'onMessage' | 'onError' | 'style' | 'containerStyle'>) {
  // A page iOS throws away is drawn again from scratch, as a fresh WebView —
  // reloading the old one would be a second load, which the guard refuses.
  const [round, setRound] = useState(0);
  const guard = useMemo(() => diagramNavGuard(), [round]);
  return (
    <WebView
      key={round}
      originWhitelist={DIAGRAM_ORIGINS}
      source={{ html }}
      onShouldStartLoadWithRequest={guard}
      onContentProcessDidTerminate={() => setRound((r) => r + 1)}
      scrollEnabled={zoom}
      directionalLockEnabled={!zoom}
      setBuiltInZoomControls={zoom}
      bounces={false}
      automaticallyAdjustContentInsets={false}
      contentInsetAdjustmentBehavior="never"
      setSupportMultipleWindows={false}
      allowsLinkPreview={false}
      dataDetectorTypes="none"
      allowFileAccess={false}
      cacheEnabled={false}
      javaScriptCanOpenWindowsAutomatically={false}
      {...rest}
    />
  );
}

function DiagramView({ code }: { code: string }) {
  const c = useColors();
  const T = useT();
  const generation = useRef(drawn.generation).current;
  const id = `${c.scheme}\n${code}`;
  const [size, setSize] = useState(() => drawn.get(id) ?? null);
  const [broken, setBroken] = useState(() => failed.has(id));
  const [box, setBox] = useState(0);
  const [full, setFull] = useState(false);
  const html = useMemo(() => mermaidPage({ code, dark: c.scheme === 'dark', background: c.card }), [code, c.scheme, c.card]);
  const done = useRef(!!(size || broken));

  const fail = () => { done.current = true; if (generation === drawn.generation) failed.set(id, true, NEGATIVE_CACHE_MS); setBroken(true); };

  useEffect(() => {
    if (done.current) return;
    const t = setTimeout(() => { if (!done.current) fail(); }, DIAGRAM_TIMEOUT_MS);
    return () => clearTimeout(t);
  }, []);

  if (broken) {
    return (
      <View testID="diagram-fallback">
        <Text style={{ fontSize: 12.5, color: c.muted, marginBottom: 5 }}>{T('diagramFailed')}</Text>
        <CodeBlock lang="mermaid" code={code} />
      </View>
    );
  }

  const inner = Math.max(0, box - 2);   // inside the 1pt border
  const { h, scaled } = size ? fitDiagram(size, inner) : { h: DIAGRAM_PLACEHOLDER_H, scaled: false };
  return (
    <View testID="diagram" accessibilityLabel="Diagram"
      onLayout={(e) => setBox(Math.floor(e.nativeEvent.layout.width))}
      style={{ alignSelf: 'stretch', height: h + 2, backgroundColor: c.card, borderWidth: 1, borderColor: c.line,
               borderRadius: 10, overflow: 'hidden', marginBottom: 9 }}>
      {inner > 0 && (
        <Page
          html={html}
          onMessage={(e) => {
            if (done.current && !size) return;
            const m = readDiagramMessage(e.nativeEvent.data);
            if (!m) return;
            if (m.t === 'error') { fail(); return; }
            done.current = true;
            if (generation === drawn.generation) drawn.set(id, { w: m.w, h: m.h });
            setSize({ w: m.w, h: m.h });
          }}
          onError={() => { if (!size) fail(); }}
          style={{ width: inner, height: h, backgroundColor: c.card, opacity: size ? 1 : 0 }}
          containerStyle={{ flex: 0, width: inner, height: h }}
        />
      )}
      {/* Over the WebView, which keeps every touch to itself; only where there
          is something more to see. */}
      {scaled && (
        <Pressable testID="diagram-open" accessibilityRole="button" accessibilityLabel={T('hoExpand')}
          onPress={() => setFull(true)} style={StyleSheet.absoluteFill} />
      )}
      {full && <FullSize code={code} onClose={() => setFull(false)} />}
    </View>
  );
}

/** A diagram over the whole screen at its own size, moved with a finger and
 *  pinched larger. The WebView does both itself, so it stays sharp. The same
 *  page as in the chat and as shut; it is not listened to, because all it could
 *  say is the size the chat already has. */
function FullSize({ code, onClose }: { code: string; onClose: () => void }) {
  const c = useColors();
  const T = useT();
  const locked = useStore((s) => s.locked);
  const insets = useSafeAreaInsets();
  const html = useMemo(() => mermaidPage({ code, dark: c.scheme === 'dark', background: c.card, full: true }), [code, c.scheme, c.card]);
  if (locked) return null;
  return (
    <Modal visible animationType="fade" onRequestClose={onClose} statusBarTranslucent supportedOrientations={['portrait']}>
      <View testID="diagram-full" style={{ flex: 1, backgroundColor: c.card, paddingTop: insets.top, paddingBottom: insets.bottom }}>
        <View style={{ flexDirection: 'row', justifyContent: 'flex-end', paddingVertical: 4, paddingHorizontal: 12 }}>
          <Pressable testID="diagram-close" accessibilityRole="button" accessibilityLabel={T('close')} onPress={onClose} hitSlop={8}
            style={{ width: 40, height: 40, borderRadius: 20, backgroundColor: c.fill, alignItems: 'center', justifyContent: 'center' }}>
            <Icon name="close" size={22} weight={400} color={c.ink} />
          </Pressable>
        </View>
        <Page html={html} zoom style={{ flex: 1, backgroundColor: c.card }} />
      </View>
    </Modal>
  );
}
