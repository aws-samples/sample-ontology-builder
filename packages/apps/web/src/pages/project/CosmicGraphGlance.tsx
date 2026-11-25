import './cosmic-glance.css';
import { useMemo } from 'react';
import { useAmbient } from '../../components/useAmbient';
import { prefersReducedMotion } from '../../components/motion';
import { conceptGraph } from '../../lib/concept-graph';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { SourceGraphPage, SourceNode } from '../../lib/source-knowledge';
import { useGraphLayout } from '../../lib/use-graph-layout';
import { numberToken, rgbToken } from '../../lib/theme';

type Point = { x: number; y: number; z: number };
type StarPoint = Point & { id: string; concept: boolean; phase: number; hue: string };
type ConstellationLink = { a: StarPoint; b: StarPoint; curve: Point[]; phase: number };

// Answer evidence is the accent's light within the star field, its moving signals too
// (the theme's, rgbToken).
const TRACE = {
  get line() {
    return rgbToken('trace-line');
  },
  get glow() {
    return rgbToken('trace-glow');
  },
  get node() {
    return rgbToken('trace-node');
  },
  get core() {
    return rgbToken('trace-core');
  },
};

const TAU = Math.PI * 2;
const clamp = (value: number) => Math.max(0, Math.min(1, value));

/** A round volume: positions are illustrative, not astronomical coordinates. */
function sphere(latitude: number, longitude: number): Point {
  const ring = Math.sin(latitude);
  return {
    x: Math.cos(longitude) * ring,
    y: -Math.cos(latitude),
    z: Math.sin(longitude) * ring,
  };
}

function between(a: Point, b: Point, t: number): Point {
  return {
    x: a.x + (b.x - a.x) * t,
    y: a.y + (b.y - a.y) * t,
    z: a.z + (b.z - a.z) * t,
  };
}

function fiber(a: Point, b: Point): Point[] {
  const center = between(a, b, 0.5);
  // Curve connections around the volume instead of stacking straight lines at its center.
  const length = Math.hypot(center.x, center.y, center.z);
  const control =
    length < 0.15
      ? { x: center.x, y: center.y - 0.38, z: center.z + 0.28 }
      : { x: center.x * 1.35, y: center.y * 1.35, z: center.z * 1.35 };
  return Array.from({ length: 13 }, (_, i) => {
    const t = i / 12;
    return between(between(a, control, t), between(control, b, t), t);
  });
}

// A few faint orbital arcs and diffuse clouds are decorative backdrop, not graph edges.
const ORBITS = Array.from({ length: 3 }, (_, orbit) =>
  Array.from({ length: 81 }, (_, i) => {
    const angle = (i / 80) * TAU * 0.82 + orbit * 2.1;
    const tilt = 0.45 + orbit * 0.9;
    const x = Math.cos(angle) * 1.035;
    const z = Math.sin(angle) * 1.035;
    return {
      x,
      y: z * Math.sin(tilt),
      z: z * Math.cos(tilt),
    };
  }),
);
const CLOUDS = [
  { x: -0.3, y: 0.12, z: 0.15, radius: 0.78, hue: 'glance-cloud-1' },
  { x: 0.28, y: -0.2, z: -0.1, radius: 0.68, hue: 'glance-cloud-2' },
  { x: 0.05, y: 0.3, z: 0.2, radius: 0.58, hue: 'glance-cloud-3' },
];

/**
 * A reversible experiment for the deck preview: actual graph nodes and a sparse set of
 * their actual connections, arranged like constellations in a slowly turning star cloud.
 * Perspective, depth fading and back-to-front drawing use the existing canvas lifecycle.
 */
export function CosmicGraphGlance({
  snapshot,
  recent,
  tracing = null,
}: {
  snapshot: KnowledgeSnapshot;
  recent?: Map<string, 'added' | 'changed'>;
  tracing?: Set<string> | null;
}) {
  const graph = useMemo(() => conceptGraph(snapshot, snapshot.tables), [snapshot]);
  const layout = useGraphLayout(graph, snapshot.tables);
  return <GlanceSky shape={layout} recent={recent} tracing={tracing} />;
}

/** A graph's nodes and connections, as the sky draws them: what kind each node is. */
export type GlanceShape = {
  nodes: { id: string; kind: string; x?: number }[];
  edges: { source: { id: string; kind: string }; target: { id: string; kind: string } }[];
};

/**
 * Knowledge read from documents alone (no database knowledge yet): its concepts, the
 * things named and what is said, and the relations between them, drawn as the sky.
 */
export function SourceGraphGlance({ page }: { page: SourceGraphPage }) {
  const shape = useMemo((): GlanceShape => {
    const kind = (node: SourceNode) =>
      node.kind === 'concept' ? 'concept' : node.kind === 'statement' ? 'term' : 'entity';
    const nodes = page.nodes.map((node) => ({ id: node.id, kind: kind(node) }));
    const at = new Map(nodes.map((node) => [node.id, node]));
    const edges = page.edges.flatMap((edge) => {
      const source = at.get(edge.subject);
      const target = at.get(edge.object);
      return source && target ? [{ source, target }] : [];
    });
    return { nodes, edges };
  }, [page]);
  return <GlanceSky shape={shape} />;
}

function GlanceSky({
  shape: layout,
  recent,
  tracing = null,
}: {
  shape: GlanceShape | undefined;
  recent?: Map<string, 'added' | 'changed'>;
  tracing?: Set<string> | null;
}) {
  const scene = useMemo(() => {
    if (!layout) return { nodes: [] as StarPoint[], edges: [] as ConstellationLink[] };
    const ordered = [...layout.nodes].sort(
      (a, b) => (a.x ?? 0) - (b.x ?? 0) || a.id.localeCompare(b.id),
    );
    const nodes: StarPoint[] = ordered.map((node, i) => {
      const latitude = Math.acos(1 - (2 * (i + 0.5)) / Math.max(1, ordered.length));
      const longitude = i * 2.399963;
      const surface = sphere(latitude, longitude);
      // Stars occupy a continuous volume, with larger concepts near its round silhouette.
      const scatter = (i * 0.618034) % 1;
      const inset =
        node.kind === 'concept' ? 0.88 + scatter * 0.12 : 0.45 + Math.cbrt(scatter) * 0.54;
      return {
        id: node.id,
        x: surface.x * inset,
        y: surface.y * inset,
        z: surface.z * inset,
        concept: node.kind === 'concept',
        phase: (i * 0.618034) % 1,
        hue:
          node.kind === 'concept'
            ? 'glance-concept'
            : node.kind === 'term'
              ? 'glance-term'
              : 'glance-table',
      };
    });
    const at = new Map(nodes.map((node) => [node.id, node]));
    const candidates = layout.edges
      .map((edge, i) => {
        const a = at.get(edge.source.id)!;
        const b = at.get(edge.target.id)!;
        return {
          a,
          b,
          phase: (i * 0.381966) % 1,
          length: Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z),
        };
      })
      .filter((edge) => edge.a && edge.b)
      .sort((a, b) => a.length - b.length);
    // A miniature cannot show every edge of a large graph legibly. Favor nearby
    // connections and bound the degree of bright hubs; the full graph stays unchanged.
    const degree = new Map<string, number>();
    const edges: ConstellationLink[] = [];
    for (const edge of candidates) {
      const a = degree.get(edge.a.id) ?? 0;
      const b = degree.get(edge.b.id) ?? 0;
      if ((a >= 4 && b >= 4) || a >= 7 || b >= 7 || edges.length >= 900) continue;
      degree.set(edge.a.id, a + 1);
      degree.set(edge.b.id, b + 1);
      edges.push({ ...edge, curve: fiber(edge.a, edge.b) });
    }
    return { nodes, edges };
  }, [layout]);

  const traced = useMemo(() => {
    if (!tracing?.size) return null;
    const ids = new Set([...tracing].map((id) => `t:${id}`));
    // Use the complete graph for the answer trace, including edges omitted from the preview.
    for (const edge of layout?.edges ?? []) {
      if (ids.has(edge.source.id) && edge.target.kind === 'concept') ids.add(edge.target.id);
      if (ids.has(edge.target.id) && edge.source.kind === 'concept') ids.add(edge.source.id);
    }
    return ids;
  }, [tracing, layout]);
  const visibleEdges = useMemo(() => {
    if (!traced) return scene.edges;
    const at = new Map(scene.nodes.map((node) => [node.id, node]));
    const key = (a: string, b: string) => JSON.stringify([a, b].sort());
    const seen = new Set(scene.edges.map((edge) => key(edge.a.id, edge.b.id)));
    const edges = [...scene.edges];
    // A connection omitted for a quiet overview must still appear when it supports
    // the answer being pointed at. Reuse the same node positions; nothing is relaid out.
    for (const [index, edge] of (layout?.edges ?? []).entries()) {
      if (!traced.has(edge.source.id) || !traced.has(edge.target.id)) continue;
      const id = key(edge.source.id, edge.target.id);
      if (seen.has(id)) continue;
      const a = at.get(edge.source.id);
      const b = at.get(edge.target.id);
      if (!a || !b) continue;
      seen.add(id);
      edges.push({ a, b, curve: fiber(a, b), phase: (index * 0.381966) % 1 });
    }
    return edges;
  }, [traced, scene, layout]);
  const still = prefersReducedMotion();

  const canvas = useAmbient(
    ({ ctx, width, height, t, still }) => {
      if (!scene.nodes.length) return;
      const time = still ? 0 : performance.now() / 1000;
      // Hover changes the evidence's appearance, never the orbit or its phase.
      const yaw = 0.38 + time * 0.065;
      const pitch = -0.24;
      const roll = -0.1;
      const scale = Math.max(1, Math.min((width - 24) / 2.25, (height - 24) / 2.25));
      const appear = still ? 1 : clamp(t / 0.8);
      const project = (point: Point) => {
        const x = point.x * Math.cos(yaw) + point.z * Math.sin(yaw);
        const z = -point.x * Math.sin(yaw) + point.z * Math.cos(yaw);
        const y = point.y * Math.cos(pitch) - z * Math.sin(pitch);
        const depth = point.y * Math.sin(pitch) + z * Math.cos(pitch);
        const perspective = 3.8 / (3.8 - depth);
        return {
          x: width / 2 + (x * Math.cos(roll) - y * Math.sin(roll)) * scale * perspective,
          y: height / 2 + (x * Math.sin(roll) + y * Math.cos(roll)) * scale * perspective,
          depth,
          perspective,
          light: clamp((depth + 0.9) / 1.8),
        };
      };

      ctx.globalCompositeOperation = 'source-over';
      ctx.globalAlpha = appear;
      // Lines faint enough on the night ground vanish into paper: the theme says how much
      // more ink they take (--glance-ink).
      const ink = numberToken('glance-ink', 1);
      const aura = ctx.createRadialGradient(
        width / 2,
        height / 2,
        0,
        width / 2,
        height / 2,
        scale * 1.12,
      );
      aura.addColorStop(0, `rgb(${rgbToken('glance-aura')} / 0.055)`);
      aura.addColorStop(0.7, `rgb(${rgbToken('glance-aura')} / 0.035)`);
      aura.addColorStop(1, `rgb(${rgbToken('glance-aura')} / 0)`);
      ctx.fillStyle = aura;
      ctx.fillRect(0, 0, width, height);

      for (const cloud of CLOUDS) {
        const center = project(cloud);
        const radius = scale * cloud.radius * center.perspective;
        const glow = ctx.createRadialGradient(center.x, center.y, 0, center.x, center.y, radius);
        glow.addColorStop(0, `rgb(${rgbToken(cloud.hue)} / 0.075)`);
        glow.addColorStop(0.45, `rgb(${rgbToken(cloud.hue)} / 0.035)`);
        glow.addColorStop(1, `rgb(${rgbToken(cloud.hue)} / 0)`);
        ctx.fillStyle = glow;
        ctx.fillRect(center.x - radius, center.y - radius, radius * 2, radius * 2);
      }

      // Broken, tilted arcs suggest depth without enclosing the stars in a wire cage.
      for (const orbit of ORBITS) {
        const points = orbit.map(project);
        for (let i = 1; i < points.length; i++) {
          const a = points[i - 1];
          const b = points[i];
          const light = (a.light + b.light) / 2;
          const fade = Math.sin((i / points.length) * Math.PI);
          ctx.strokeStyle = `rgb(${rgbToken('glance-arc')} / ${Math.min(1, (0.012 + light ** 3 * 0.085) * fade * ink)})`;
          ctx.lineWidth = 0.5;
          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(b.x, b.y);
          ctx.stroke();
        }
      }

      const density = Math.min(1, Math.sqrt(180 / Math.max(1, scene.edges.length)));
      for (const [index, edge] of visibleEdges.entries()) {
        const points = edge.curve.map(project);
        const depth = points.reduce((sum, p) => sum + p.light, 0) / points.length;
        const active = Boolean(traced?.has(edge.a.id) && traced.has(edge.b.id));
        const weight = traced ? 0.6 : 1;
        ctx.beginPath();
        points.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
        if (active) {
          ctx.strokeStyle = `rgb(${TRACE.glow} / ${0.025 + depth * 0.035})`;
          ctx.lineWidth = 2.4;
          ctx.stroke();
        }
        ctx.strokeStyle = active
          ? `rgb(${TRACE.line} / ${0.18 + depth * 0.27})`
          : `rgb(${rgbToken('glance-edge')} / ${Math.min(1, (0.025 + depth ** 2 * 0.19) * density * weight * ink)})`;
        ctx.lineWidth = active ? 0.8 : 0.55;
        ctx.stroke();

        // A few signals at a time: never a simultaneous bloom over every connection.
        const stride = Math.max(1, Math.ceil(scene.edges.length / 36));
        if (still || (traced ? !active : index % stride !== 0)) continue;
        // The same clock and speed on both sides of a highlight change: a signal
        // keeps traveling from its current position rather than jumping or accelerating.
        const progress = (time * 0.12 + edge.phase) % 1;
        if (progress > 0.42) continue;
        const position = (progress / 0.42) * (points.length - 1);
        const first = Math.min(points.length - 2, Math.floor(position));
        const a = points[first];
        const b = points[first + 1];
        const mix = position - first;
        const px = a.x + (b.x - a.x) * mix;
        const py = a.y + (b.y - a.y) * mix;
        const intensity = Math.sin((progress / 0.42) * Math.PI) * (0.25 + depth * 0.55);
        const glow = ctx.createRadialGradient(px, py, 0, px, py, 4);
        const signal = active ? TRACE.glow : rgbToken('glance-signal');
        glow.addColorStop(
          0,
          `rgb(${active ? TRACE.core : rgbToken('glance-signal-core')} / ${intensity})`,
        );
        glow.addColorStop(0.25, `rgb(${signal} / ${intensity * 0.6})`);
        glow.addColorStop(1, `rgb(${signal} / 0)`);
        ctx.fillStyle = glow;
        ctx.fillRect(px - 4, py - 4, 8, 8);
      }

      const projected = scene.nodes
        .map((node) => ({ node, ...project(node) }))
        .sort((a, b) => a.depth - b.depth);
      const crowd = Math.max(0.65, Math.min(1, Math.sqrt(160 / scene.nodes.length)));
      for (const p of projected) {
        const active = Boolean(traced?.has(p.node.id));
        const learned = recent?.has(p.node.id);
        const weight = traced ? 0.58 : 1;
        const radius = Math.max(
          active ? 1.05 : 0,
          (p.node.concept ? 1.55 : 0.85) * p.perspective * crowd * (active ? 1.18 : 1),
        );
        const brightness = active ? 0.52 + p.light * 0.25 : (0.16 + p.light ** 1.5 * 0.84) * weight;
        if (active || ((p.node.concept || learned) && p.light > 0.35)) {
          const halo = radius * (active ? 4 : 3.5);
          const glow = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, halo);
          const hue = active ? TRACE.glow : rgbToken('glance-signal');
          glow.addColorStop(0, `rgb(${hue} / ${brightness * (active ? 0.28 : 0.38)})`);
          glow.addColorStop(1, `rgb(${hue} / 0)`);
          ctx.fillStyle = glow;
          ctx.fillRect(p.x - halo, p.y - halo, halo * 2, halo * 2);
        }
        ctx.fillStyle = `rgb(${active ? TRACE.node : learned ? rgbToken('glance-learned') : rgbToken(p.node.hue)} / ${Math.min(1, brightness)})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, Math.max(0.45, radius), 0, TAU);
        ctx.fill();
        if (active || (p.node.concept && p.light > 0.8)) {
          ctx.fillStyle = `rgb(${active ? TRACE.core : rgbToken('glance-star')} / ${brightness * 0.7})`;
          ctx.beginPath();
          ctx.arc(p.x - radius * 0.2, p.y - radius * 0.2, radius * 0.3, 0, TAU);
          ctx.fill();
        }
      }
      ctx.globalAlpha = 1;
    },
    [scene, still ? traced : null, still ? recent : null],
    { fps: 24 },
  );

  return (
    <canvas
      ref={canvas}
      className="graph-glance graph-glance-cosmic"
      aria-hidden="true"
      data-laid={layout ? '' : undefined}
      data-traced={traced?.size}
      data-preview="cosmic"
    />
  );
}
