import React, { useState } from 'react';
import { View } from 'react-native';
import Svg, { Circle, G, Line, Path, Polyline, Rect, Text as SvgText } from 'react-native-svg';
import { useColors } from '../theme';
import { CHART_COLORS } from '../mermaid-page';
import { Text } from './ui';
import { axisOf, chartData, shortNumber, slices } from '../widgets';
import { useT } from '../store';
import { locale } from '../i18n';
import { Frame, Title } from './widget-kit';

const H = 180;
const LEFT = 36;
const BOTTOM = 22;
/** At most this many category names under the axis; the rest are skipped. */
const X_LABELS = 6;

/** A line, bar, pie or donut chart, drawn with the app's own SVG. */
export function ChartCard({ input }: { input: any }) {
  const c = useColors();
  const [w, setW] = useState(300);
  const T = useT();
  const pie = input.type === 'pie' || input.type === 'donut';
  // Capped: a thousand points would be a thousand shapes on a phone (`chartData`).
  const data = chartData(input, T('wgOther'));
  const series = data.series;
  const labels = data.labels;
  const unit = input.unit ?? '';
  const color = (i: number) => CHART_COLORS[i % CHART_COLORS.length];
  const legend = pie
    ? labels.map((l, i) => ({ name: l, color: color(i), value: series[0].values[i] }))
    : series.length > 1 || series[0].name ? series.map((s, i) => ({ name: s.name || `#${i + 1}`, color: color(i), value: undefined as number | undefined })) : [];
  const total = pie ? series[0].values.reduce((a, v) => a + Math.max(0, v), 0) : 0;
  return (
    <Frame>
      {!!input.title && <Title>{input.title}</Title>}
      <View onLayout={(e) => setW(Math.max(160, Math.round(e.nativeEvent.layout.width)))}>
        {pie ? <Pie values={series[0].values} donut={input.type === 'donut'} w={w} />
             : <Plot type={input.type} series={series} labels={labels} w={w} line={c.line} text={c.muted} color={color} />}
      </View>
      {legend.length > 0 && (
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', columnGap: 14, rowGap: 6 }}>
          {legend.map((l, i) => (
            <View key={i} style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
              <View style={{ width: 10, height: 10, borderRadius: 3, backgroundColor: l.color }} />
              <Text style={{ fontSize: 12.5, color: c.text2 }}>
                {l.name}
                {l.value != null && <Text style={{ color: c.muted }}>{`  ${shortNumber(l.value, locale())}${unit}  ${total ? Math.round(100 * l.value / total) : 0}%`}</Text>}
              </Text>
            </View>
          ))}
        </View>
      )}
    </Frame>
  );
}

function Pie({ values, donut, w }: { values: number[]; donut: boolean; w: number }) {
  const c = useColors();
  const r = Math.min(H, w) / 2 - 4;
  const paths = slices(values, w / 2, H / 2, r, donut ? r * 0.58 : 0);
  return (
    <Svg width={w} height={H}>
      {paths.map((d, i) => <Path key={i} d={d} fill={CHART_COLORS[i % CHART_COLORS.length]} stroke={c.card} strokeWidth={1.5} />)}
    </Svg>
  );
}

function Plot({ type, series, labels, w, line, text, color }: {
  type: 'line' | 'bar'; series: { values: number[] }[]; labels: string[]; w: number;
  line: string; text: string; color: (i: number) => string;
}) {
  const axis = axisOf(series.flatMap((s) => s.values));
  const plotW = w - LEFT - 4;
  const plotH = H - BOTTOM - 6;
  const y = (v: number) => 6 + plotH - ((v - axis.min) / (axis.max - axis.min)) * plotH;
  const n = labels.length;
  const band = plotW / n;
  const x = (i: number) => LEFT + band * i + band / 2;
  const every = Math.ceil(n / X_LABELS);
  const barW = Math.max(2, (band * 0.7) / series.length);
  return (
    <Svg width={w} height={H}>
      {axis.ticks.map((t) => (
        <G key={t}>
          <Line x1={LEFT} x2={w - 4} y1={y(t)} y2={y(t)} stroke={line} strokeWidth={1} />
          <SvgText x={LEFT - 6} y={y(t) + 4} fontSize={10} fill={text} textAnchor="end">{shortNumber(t, locale())}</SvgText>
        </G>
      ))}
      {labels.map((l, i) => (i % every === 0 ? (
        <SvgText key={i} x={x(i)} y={H - 6} fontSize={10} fill={text} textAnchor="middle">
          {l.length > 10 ? `${l.slice(0, 9)}…` : l}
        </SvgText>
      ) : null))}
      {type === 'bar' ? series.map((s, k) => s.values.map((v, i) => {
        const top = y(Math.max(0, v)), bottom = y(Math.min(0, v));
        return <Rect key={`${k}-${i}`} x={x(i) - (barW * series.length) / 2 + k * barW} y={top}
                     width={barW - 1} height={Math.max(1, bottom - top)} rx={2} fill={color(k)} />;
      })) : series.map((s, k) => (
        <G key={k}>
          <Polyline points={s.values.map((v, i) => `${x(i)},${y(v)}`).join(' ')} fill="none"
                    stroke={color(k)} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
          {n <= 24 && s.values.map((v, i) => <Circle key={i} cx={x(i)} cy={y(v)} r={2.5} fill={color(k)} />)}
        </G>
      ))}
    </Svg>
  );
}
