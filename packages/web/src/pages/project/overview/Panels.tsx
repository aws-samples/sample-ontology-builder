import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { conceptGraph, layoutGraph } from '../../../lib/concept-graph';
import type { KnowledgeSnapshot } from '../../../lib/knowledge';
import type { GrowthPoint } from '../../../lib/overview';

/** Drawn at its real size, so its words are not stretched with it. */
function useSize<T extends Element>() {
  const ref = useRef<T>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) =>
      setSize({ width: entry.contentRect.width, height: entry.contentRect.height }),
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, size] as const;
}

/**
 * The knowledge graph as the canvas's light source: concepts glowing, the relations
 * between them as arcs of light; the one pressed and its neighbours brighter. Drawn at
 * the panel's real size, fitted to the concepts, so words keep their size.
 */
export function GraphGlow(props: {
  snapshot: KnowledgeSnapshot;
  selected: string | null;
  onPick: (concept: string, element: Element) => void;
}) {
  const [ref, size] = useSize<HTMLDivElement>();
  return (
    <div ref={ref} className="graph-glow">
      {size.width > 0 && <GlowField {...props} width={size.width} height={size.height} />}
    </div>
  );
}

const PAD = { x: 70, y: 46 };

function GlowField({
  snapshot,
  selected,
  onPick,
  width,
  height,
}: {
  snapshot: KnowledgeSnapshot;
  selected: string | null;
  onPick: (concept: string, element: Element) => void;
  width: number;
  height: number;
}) {
  const graph = useMemo(() => conceptGraph(snapshot, snapshot.tables), [snapshot]);
  const layout = useMemo(() => layoutGraph(graph, snapshot.tables), [graph, snapshot.tables]);
  const concepts = layout.nodes.filter((n) => n.kind === 'concept');
  const xs = concepts.map((n) => n.x);
  const ys = concepts.map((n) => n.y);
  const [minX, maxX, minY, maxY] = [
    Math.min(...xs),
    Math.max(...xs),
    Math.min(...ys),
    Math.max(...ys),
  ];
  const scale = Math.min(
    (width - 2 * PAD.x) / Math.max(maxX - minX, 1),
    (height - 2 * PAD.y) / Math.max(maxY - minY, 1),
  );
  const offset = {
    x: (width - (maxX - minX) * scale) / 2 - minX * scale,
    y: (height - (maxY - minY) * scale) / 2 - minY * scale,
  };
  const at = new Map(
    concepts.map((n) => [n.ref, { x: n.x * scale + offset.x, y: n.y * scale + offset.y }]),
  );
  const info = new Map(graph.concepts.map((c) => [c.concept.name, c]));
  const near = new Set<string>();
  if (selected) {
    for (const link of graph.links) {
      if (link.from === selected) near.add(link.to);
      if (link.to === selected) near.add(link.from);
    }
  }
  const most = Math.max(1, ...graph.concepts.map((c) => c.tables.length));
  return (
    <svg width={width} height={height} role="group" aria-label="지식 그래프">
      <defs>
        <radialGradient id="glow-node">
          <stop offset="0%" stopColor="rgb(225 244 248)" stopOpacity="0.9" />
          <stop offset="35%" stopColor="rgb(127 214 232)" stopOpacity="0.32" />
          <stop offset="100%" stopColor="rgb(127 214 232)" stopOpacity="0" />
        </radialGradient>
      </defs>
      {graph.links.map((link) => {
        const a = at.get(link.from);
        const b = at.get(link.to);
        if (!a || !b) return null;
        const on = !selected || link.from === selected || link.to === selected;
        // A bundle of fine arcs, one per relation between the two, fanned a little:
        // light drawn between two points, thicker where more ties them.
        const length = Math.hypot(b.x - a.x, b.y - a.y);
        const fibers = Math.min(2 + link.relations.length * 2, 12);
        const key = `${link.from}>${link.to}`;
        return (
          <g key={key} className={`glow-edge${on ? ' on' : ''}${link.measured ? '' : ' stated'}`}>
            {Array.from({ length: fibers }, (_, i) => {
              const spread = (i / Math.max(fibers - 1, 1) - 0.5) * length * 0.16;
              const mx = (a.x + b.x) / 2 + spread * 0.4;
              const my = (a.y + b.y) / 2 - length * 0.18 + spread;
              return <path key={i} d={`M ${a.x} ${a.y} Q ${mx} ${my} ${b.x} ${b.y}`} />;
            })}
          </g>
        );
      })}
      {concepts.map((node) => {
        const p = at.get(node.ref)!;
        const c = info.get(node.ref);
        const on = !selected || node.ref === selected || near.has(node.ref);
        const r = 16 + 26 * Math.sqrt((c?.tables.length ?? 1) / most);
        return (
          <g
            key={node.id}
            className={`glow-node${on ? ' on' : ''}${node.ref === selected ? ' selected' : ''}${
              c?.isolated ? ' isolated' : ''
            }`}
            transform={`translate(${p.x} ${p.y})`}
            role="button"
            tabIndex={0}
            aria-label={`개념 ${c?.concept.label ?? node.ref}`}
            onClick={(event) => onPick(node.ref, event.currentTarget)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                onPick(node.ref, event.currentTarget);
              }
            }}
          >
            <circle r={r} fill="url(#glow-node)" className="glow-halo" />
            <circle r={3.4} className="glow-core" />
            <text y={-12} textAnchor="middle">
              {c?.concept.label ?? node.ref}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

const MARK: Record<GrowthPoint['origin'], string> = {
  analysis: '분석',
  change: '편집',
  conversation: '대화',
  other: '',
};

/** How the knowledge grew, version by version: its checked metrics, tables and joins. */
export function GrowthChart({ points }: { points: GrowthPoint[] }) {
  const [ref, size] = useSize<HTMLDivElement>();
  return (
    <div ref={ref} className="growth-box">
      {size.width > 0 && <GrowthLines points={points} width={size.width} height={size.height} />}
    </div>
  );
}

function GrowthLines({
  points,
  width,
  height,
}: {
  points: GrowthPoint[];
  width: number;
  height: number;
}) {
  const pad = { left: 36, right: 16, top: 26, bottom: 24 };
  const max = Math.max(1, ...points.map((p) => Math.max(p.metrics, p.joins, p.tables)));
  const x = (i: number) =>
    pad.left + (points.length > 1 ? (i / (points.length - 1)) * (width - pad.left - pad.right) : 0);
  const y = (v: number) => pad.top + (1 - v / max) * (height - pad.top - pad.bottom);
  const line = (pick: (p: GrowthPoint) => number) =>
    points.map((p, i) => `${i ? 'L' : 'M'} ${x(i).toFixed(1)} ${y(pick(p)).toFixed(1)}`).join(' ');
  const area = (pick: (p: GrowthPoint) => number) =>
    `${line(pick)} L ${x(points.length - 1)} ${height - pad.bottom} L ${x(0)} ${height - pad.bottom} Z`;
  const ticks = [0, Math.round(max / 2), max];
  return (
    <svg
      className="growth-chart"
      width={width}
      height={height}
      role="img"
      aria-label={`지식 버전 ${points.length}개의 검증된 지표·조인·테이블 수`}
    >
      <defs>
        <linearGradient id="growth-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="rgb(127 214 232)" stopOpacity="0.28" />
          <stop offset="100%" stopColor="rgb(127 214 232)" stopOpacity="0" />
        </linearGradient>
      </defs>
      {ticks.map((t) => (
        <g key={t} className="growth-grid">
          <line x1={pad.left} x2={width - pad.right} y1={y(t)} y2={y(t)} />
          <text x={pad.left - 8} y={y(t) + 4} textAnchor="end">
            {t}
          </text>
        </g>
      ))}
      <path d={area((p) => p.metrics)} fill="url(#growth-fill)" />
      <path d={line((p) => p.joins)} className="growth-line joins" />
      <path d={line((p) => p.tables)} className="growth-line tables" />
      <path d={line((p) => p.metrics)} className="growth-line metrics" />
      {points.map((p, i) => (
        <g key={p.version} transform={`translate(${x(i)} ${y(p.metrics)})`} className="growth-mark">
          <circle r={3} data-origin={p.origin} />
          {(i === points.length - 1 || p.origin !== points[i - 1]?.origin) && (
            <text y={-10} textAnchor="middle">
              {`v${p.version} ${MARK[p.origin]}`}
            </text>
          )}
        </g>
      ))}
    </svg>
  );
}
