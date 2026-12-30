import {
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type Dispatch,
  type SetStateAction,
} from 'react';
import { useTranslation } from 'react-i18next';
import { useAmbient } from '../../components/useAmbient';
import { hueOf } from '../../components/viz/palette';
import { rgbToken } from '../../lib/theme';
import { paintMarker, paintStrands } from '../../components/viz/strands';
import { answerNumber, compactKo, type Reading } from '../../lib/format';
import type { Series } from '../../lib/answer-trend';
import { nearestTime, timeTicks, trendGeometry, type Box } from '../../lib/trend';

const HEIGHT = 232;
const PAD = { top: 18, right: 88, bottom: 30, left: 52 };
// One series is named by the chart's title, so it needs no room for names at its end.
const padFor = (count: number) => (count > 1 ? PAD : { ...PAD, right: 24 });

/** The time two charts of one report point at together. */
export type TrendCursor = [number | null, Dispatch<SetStateAction<number | null>>];

/**
 * An answer along time, drawn as light. Each series is its exact line (the mark read),
 * with strands and a curtain drawn only from its own values; a missing time is a gap.
 * The crosshair finds the nearest time under the pointer or from the arrow keys and says
 * every series' value there; the legend shows or hides a series without repainting the
 * others; the table under the chart holds every value.
 */
export function TrendChart({
  xs,
  series,
  label,
  reading,
  decimals,
  linked,
}: {
  xs: string[];
  series: Series[];
  label: string;
  reading: Reading;
  decimals?: number;
  linked?: {
    cursor: TrendCursor;
    values: string[];
  };
}) {
  const { t } = useTranslation('project');
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  useEffect(() => {
    const el = frame.current;
    if (!el) return;
    const seen = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    seen.observe(el);
    return () => seen.disconnect();
  }, []);
  const [hidden, setHidden] = useState<Set<number>>(() => new Set());
  const ownCursor = useState<number | null>(null);
  const [active, setAt] = linked?.cursor ?? ownCursor;
  const at = active !== null && active < xs.length ? active : null;
  const height = linked ? 178 : HEIGHT;
  const hintId = useId();
  const pad = padFor(series.length);
  const box: Box = { width, height, ...pad };
  const shown = series.map((s, i) => (hidden.has(i) ? s.values.map(() => null) : s.values));
  const geometry = trendGeometry(shown, xs.length, box);
  // What the canvas draws from: drawn in again when the data shown changes; a new width is
  // only drawn again (the canvas follows its size by itself).
  const drawn = `${JSON.stringify(shown)}|${xs.length}`;
  // As many time labels as fit, one per 90px at most, always the first and the last.
  const labelled = new Set(timeTicks(xs.length, geometry.x, linked ? 120 : 90));
  const say = (v: number) => answerNumber(String(v), reading, decimals, false);
  const flat = series.length === 1 ? geometry.runs[0].flat() : [];
  const peak = flat.length ? flat.reduce((a, b) => (b.value > a.value ? b : a)) : null;

  const selected = at ?? peak?.i;
  const canvas = useAmbient(
    ({ ctx, width, height, t: time, still }) => {
      // A canvas resize can paint before the axis observer updates React.
      // For reduced motion this may be the only frame at the new size.
      const plot =
        width === box.width && height === box.height
          ? geometry
          : trendGeometry(shown, xs.length, { ...pad, width, height });
      const reveal = still ? 1 : Math.min(1, time / 1.1);
      const eased = 1 - (1 - reveal) ** 3;
      // A hairline grid, one shade off the surface: recessive, never dashed.
      ctx.strokeStyle = `rgb(${rgbToken('pearl')} / 0.12)`;
      ctx.lineWidth = 1;
      for (const tick of plot.ticks) {
        const y = Math.round(plot.y(tick)) + 0.5;
        ctx.beginPath();
        ctx.moveTo(pad.left, y);
        ctx.lineTo(width - pad.right, y);
        ctx.stroke();
      }
      plot.runs.forEach((runs, s) => {
        if (hidden.has(s)) return;
        const rgb = hueOf(s, series.length);
        for (const run of runs) {
          if (run.length === 1) {
            paintMarker(ctx, run[0], rgb, time);
            continue;
          }
          paintStrands(ctx, run, {
            rgb,
            baseline: Math.min(plot.baseline, height - pad.bottom),
            t: time,
            reveal: eased,
            strands: series.length === 1 ? 6 : 4,
            curtainAlpha: series.length === 1 ? 0.12 : 0.045,
          });
        }
      });
      if (peak && reveal >= 1) {
        const point =
          plot === geometry ? peak : { ...peak, x: plot.x(peak.i), y: plot.y(peak.value) };
        paintMarker(ctx, point, hueOf(0, 1), time);
      }
    },
    [drawn],
    // A shimmer, not a motion to follow: twenty frames a second.
    { fps: 20 },
  );

  const move = (event: KeyboardEvent<HTMLDivElement>) => {
    const last = xs.length - 1;
    const step: Record<string, number> = { ArrowRight: 1, ArrowLeft: -1 };
    if (event.key in step) {
      event.preventDefault();
      setAt((i) =>
        Math.max(0, Math.min(last, (i ?? (step[event.key] > 0 ? -1 : last + 1)) + step[event.key])),
      );
    } else if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault();
      setAt(event.key === 'Home' ? 0 : last);
    } else if (event.key === 'Escape') {
      setAt(null);
    }
  };
  const readout =
    at === null
      ? []
      : series.map((s, i) => ({ s, i, v: s.values[at] })).filter(({ i }) => !hidden.has(i));
  // Each series named at its end; names too close are moved apart, never over each other.
  const ends = geometry.runs
    .map((runs, s) => ({ s, end: runs.at(-1)?.at(-1), y: runs.at(-1)?.at(-1)?.y ?? 0 }))
    .filter((e) => e.end && !hidden.has(e.s) && series.length > 1)
    .sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 15);

  return (
    <figure className="trend">
      {linked && selected != null && (
        <figcaption className="trend-readout">
          <span>{xs[selected]}</span>
          <strong>
            {at === null
              ? t('answer.peak', { value: linked.values[selected] })
              : linked.values[selected]}
          </strong>
        </figcaption>
      )}
      <div
        ref={frame}
        className="trend-plot"
        style={{ height }}
        tabIndex={0}
        role="group"
        aria-label={t('answer.trend', { label })}
        aria-describedby={hintId}
        onKeyDown={move}
        onPointerMove={(event) => {
          const left = event.currentTarget.getBoundingClientRect().left;
          setAt(nearestTime(event.clientX - left, xs.length, geometry.x));
        }}
        onPointerLeave={(event) => {
          if (!linked || event.pointerType !== 'touch') setAt(null);
        }}
        onPointerDown={
          linked
            ? (event) => {
                const left = event.currentTarget.getBoundingClientRect().left;
                setAt(nearestTime(event.clientX - left, xs.length, geometry.x));
              }
            : undefined
        }
        onBlur={linked ? undefined : () => setAt(null)}
      >
        <canvas ref={canvas} className="trend-canvas" aria-hidden="true" />
        <div className="trend-axis" aria-hidden="true">
          {geometry.ticks.map((tick) => (
            <span key={tick} className="trend-tick-y" style={{ top: geometry.y(tick) }}>
              {compactKo(tick, reading)}
            </span>
          ))}
          {xs.map((x, i) =>
            labelled.has(i) ? (
              <span
                key={i}
                className="trend-tick-x"
                data-edge={i === 0 ? 'start' : i === xs.length - 1 ? 'end' : undefined}
                style={{ left: geometry.x(i) }}
              >
                {x}
              </span>
            ) : null,
          )}
          {ends.map(({ s, end, y }) => (
            <span
              key={s}
              className="trend-end"
              style={{
                top: y,
                left: end!.x + 10,
                ['--series' as string]: `rgb(${hueOf(s, series.length)})`,
              }}
            >
              {series[s].name}
            </span>
          ))}
          {peak && !linked && (
            <span className="trend-peak" style={{ top: peak.y - 12, left: peak.x }}>
              {t('answer.peak', { value: say(peak.value) })}
            </span>
          )}
        </div>
        {at !== null && (
          <>
            <span className="trend-crosshair" style={{ left: geometry.x(at) }} aria-hidden="true" />
            {readout.map(({ i, v }) =>
              v === null ? null : (
                <span
                  key={i}
                  className="trend-dot"
                  aria-hidden="true"
                  style={{
                    left: geometry.x(at),
                    top: geometry.y(v),
                    ['--series' as string]: `rgb(${hueOf(i, series.length)})`,
                  }}
                />
              ),
            )}
            {!linked && (
              <div
                className="glass trend-tooltip"
                data-strength="strong"
                style={{
                  left: Math.max(0, Math.min(geometry.x(at) + 14, width - 190)),
                  top: pad.top,
                }}
                aria-hidden="true"
              >
                <strong className="trend-tooltip-time">{xs[at]}</strong>
                {readout.map(({ s, i, v }) => (
                  <span key={i} className="trend-tooltip-row">
                    <i style={{ background: `rgb(${hueOf(i, series.length)})` }} />
                    <strong>{v === null ? '-' : say(v)}</strong>
                    <small>{series.length > 1 ? s.name : label}</small>
                  </span>
                ))}
              </div>
            )}
          </>
        )}
      </div>
      <p id={hintId} className="visually-hidden">
        {t('answer.trendHint')}
      </p>
      {/* What the crosshair reads, said to a screen reader as it moves. */}
      {!linked && (
        <p className="visually-hidden" aria-live="polite">
          {at === null
            ? ''
            : `${xs[at]}: ${readout
                .map(
                  ({ s, v }) =>
                    `${series.length > 1 ? s.name : label} ${v === null ? t('answer.noValue') : say(v)}`,
                )
                .join(', ')}`}
        </p>
      )}
      {series.length > 1 && (
        <ul className="trend-legend" aria-label={t('answer.series', { label })}>
          {series.map((s, i) => (
            <li key={s.name}>
              <button
                type="button"
                aria-pressed={!hidden.has(i)}
                style={{ ['--series' as string]: `rgb(${hueOf(i, series.length)})` }}
                // The last series shown stays: a chart of nothing says nothing.
                disabled={!hidden.has(i) && hidden.size === series.length - 1}
                onClick={() =>
                  setHidden((h) => {
                    const next = new Set(h);
                    if (next.has(i)) next.delete(i);
                    else next.add(i);
                    return next;
                  })
                }
              >
                <span className="trend-legend-key" aria-hidden="true" />
                {s.name}
              </button>
            </li>
          ))}
        </ul>
      )}
    </figure>
  );
}
