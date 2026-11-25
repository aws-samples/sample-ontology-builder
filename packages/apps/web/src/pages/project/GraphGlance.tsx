import { CosmicGraphGlance } from './CosmicGraphGlance';
import { useAnswerTrace } from '../../lib/answer-trace';
import { useMemo, useRef } from 'react';
import { prefersReducedMotion } from '../../components/motion';
import { useAmbient, type Frame } from '../../components/useAmbient';
import { conceptGraph } from '../../lib/concept-graph';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { laneOf } from '../../lib/knowledge-map';
import { growthOrder } from '../../lib/growth-order';
import { grownKey, useGrownOnce } from '../../lib/grown-once';
import { useGraphLayout } from '../../lib/use-graph-layout';
import { layoutGlance } from '../../lib/glance-layout';
import { glowComposite, rgbToken } from '../../lib/theme';

// The hues of the knowledge graph's kinds (as the full graph draws them), named by their
// theme tokens (rgbToken): concepts in the accent's light, event tables plaster,
// reference tables the documents' tone, the others the accent; terms green.
const HUE = {
  concept: 'concept',
  event: 'glance-event',
  reference: 'source-doc',
  snapshot: 'teal',
  term: 'success',
};

type Placed = {
  id: string;
  x: number;
  y: number;
  r: number;
  hue: string;
  concept: boolean;
  lit: boolean;
  phase: number;
};

/** Nothing to draw yet: the layout has not come. */
const NO_SCENE = {
  nodes: [] as Placed[],
  edges: [] as { a: Placed; b: Placed; strong: boolean; phase: number }[],
  grown: growthOrder([], []),
};

/**
 * The knowledge graph at a glance: the same concepts, tables and relations the full graph
 * has, spread to fit the preview, in the same hues. It grows into view as knowledge spreads,
 * from the most connected concept out along its relations (lib/growth-order), what was
 * learned lately arriving last and blooming. Grown, a pulse travels each relation now and
 * then. Decoration over counts said in words beside it (aria-hidden).
 */
export function GraphGlance({
  snapshot,
  recent,
  tracing = null,
}: {
  snapshot: KnowledgeSnapshot;
  recent?: Map<string, 'added' | 'changed'>;
  /** Tables an answer was counted from: they and their concepts are lit, the rest recede. */
  tracing?: Set<string> | null;
}) {
  // Laid out in a worker (lib/use-graph-layout); nothing is drawn until it has come.
  const graph = useMemo(() => conceptGraph(snapshot, snapshot.tables), [snapshot]);
  const layout = useGraphLayout(graph, snapshot.tables);
  const scene = useMemo(() => {
    if (!layout) return NO_SCENE;
    const tables = new Map(snapshot.tables.map((t) => [t.id, t]));
    const nodes: Placed[] = layout.nodes.map((node, i) => ({
      id: node.id,
      x: node.x,
      y: node.y,
      r: node.kind === 'concept' ? node.r : node.kind === 'table' ? 8 : 6,
      hue:
        node.kind === 'concept'
          ? HUE.concept
          : node.kind === 'table'
            ? HUE[laneOf(tables.get(node.ref)!)]
            : HUE.term,
      concept: node.kind === 'concept',
      lit: recent?.has(node.id) ?? false,
      phase: (i * 2.399) % (Math.PI * 2),
    }));
    const at = new Map(nodes.map((n) => [n.id, n]));
    const edges = layout.edges
      .map((e, i) => ({
        a: at.get(e.source.id)!,
        b: at.get(e.target.id)!,
        strong: e.kind === 'relation',
        phase: (i * 0.618) % 1,
      }))
      .filter((e) => e.a && e.b);
    const grown = growthOrder(
      nodes.map((n) => n.id),
      edges.map((e) => [e.a.id, e.b.id]),
      new Set(nodes.filter((n) => n.lit).map((n) => n.id)),
    );
    return { nodes, edges, grown };
  }, [layout, snapshot, recent]);

  // What an answer was counted from: its tables, and the concepts they are joined to here.
  const traced = useMemo(() => {
    if (!tracing?.size) return null;
    const ids = new Set([...tracing].map((id) => `t:${id}`));
    for (const e of scene.edges) {
      if (ids.has(e.a.id) && e.b.concept) ids.add(e.b.id);
      if (ids.has(e.b.id) && e.a.concept) ids.add(e.a.id);
    }
    return ids;
  }, [tracing, scene]);
  // How far the graph has turned to what is traced (0..1), eased a little each frame.
  const turn = useRef(0);
  const still = prefersReducedMotion();
  // Grown once already: drawn grown, its growth not played again.
  const grownBefore = useGrownOnce(grownKey(scene.nodes.map((n) => n.id)));
  const fitted = useRef<{
    nodes: Placed[];
    width: number;
    height: number;
    positions: ReturnType<typeof layoutGlance>;
  } | null>(null);

  const canvas = useAmbient(
    ({ ctx, width, height, t, still }: Frame) => {
      const { grown } = scene;
      if (
        fitted.current?.nodes !== scene.nodes ||
        fitted.current.width !== width ||
        fitted.current.height !== height
      ) {
        fitted.current = {
          nodes: scene.nodes,
          width,
          height,
          positions: layoutGlance(scene.nodes, width, height),
        };
      }
      const positions = fitted.current.positions;
      // Time since the graph began to grow; fully grown for a reader who asks for less motion.
      const age = still ? grown.done + 1 : grownBefore ? t + grown.done + 1.2 : t;
      const bornOf = (n: Placed) => grown.born.get(n.id) ?? 0;
      // How far a node has arrived (0..1): it grows in with a soft overshoot.
      const arrived = (n: Placed) => {
        const u = Math.min(1, Math.max(0, (age - bornOf(n)) / 0.45));
        return u === 0 ? 0 : 1 + 2.2 * (u - 1) ** 3 + 1.2 * (u - 1) ** 2;
      };
      // A slight drift, so the graph reads as alive rather than printed.
      const sway = (n: Placed) => {
        const p = positions.get(n.id)!;
        return {
          x: p.x + (still ? 0 : Math.sin(t * 0.35 + n.phase) * 1.6),
          y: p.y + (still ? 0 : Math.cos(t * 0.28 + n.phase) * 1.3),
        };
      };
      turn.current += ((traced ? 1 : 0) - turn.current) * (still ? 1 : 0.14);
      const blend = turn.current;
      // A traced node shines; one not traced recedes as the trace comes in.
      const weight = (id: string) =>
        traced ? (traced.has(id) ? 1 + 0.9 * blend : 1 - 0.75 * blend) : 1;
      ctx.globalCompositeOperation = glowComposite();
      ctx.globalAlpha = 0.9;
      scene.edges.forEach((e, index) => {
        // An edge reaches out from the node known first to the one it brings, arriving with it.
        const [near, far] = grown.from[index] === 'a' ? [e.a, e.b] : [e.b, e.a];
        const reach = Math.min(1, Math.max(0, (age - (bornOf(far) - 0.3)) / 0.3));
        if (reach <= 0) return;
        const a = sway(near);
        const full = sway(far);
        const b = { x: a.x + (full.x - a.x) * reach, y: a.y + (full.y - a.y) * reach };
        const line = ctx.createLinearGradient(a.x, a.y, b.x, b.y);
        const w = Math.min(weight(near.id), weight(far.id));
        line.addColorStop(0, `rgb(${rgbToken(near.hue)} / ${(e.strong ? 0.26 : 0.12) * w})`);
        line.addColorStop(1, `rgb(${rgbToken(far.hue)} / ${(e.strong ? 0.26 : 0.12) * w})`);
        ctx.strokeStyle = line;
        ctx.lineWidth = e.strong ? 1.4 : 1;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();
        // The growing tip is bright, like a line being drawn.
        if (reach < 1) {
          const tip = ctx.createRadialGradient(b.x, b.y, 0, b.x, b.y, 5);
          tip.addColorStop(0, `rgb(${rgbToken('shine')} / 0.7)`);
          tip.addColorStop(1, `rgb(${rgbToken('shine')} / 0)`);
          ctx.fillStyle = tip;
          ctx.fillRect(b.x - 5, b.y - 5, 10, 10);
          return;
        }
        // Once grown, a pulse runs each relation now and then: what is known moving along
        // what joins it.
        if (still || age < grown.done + 0.4) return;
        // Along what an answer drew on, the pulses run quicker and brighter.
        const along = traced?.has(near.id) && traced.has(far.id);
        if (traced && !along && blend > 0.5) return;
        const p = (t / (along ? 1.4 : 3.6) + e.phase) % 1;
        const px = a.x + (b.x - a.x) * p;
        const py = a.y + (b.y - a.y) * p;
        const bead = ctx.createRadialGradient(px, py, 0, px, py, 6);
        bead.addColorStop(
          0,
          `rgb(${rgbToken('shine')} / ${(along ? 0.67 : 0.38) * Math.sin(p * Math.PI)})`,
        );
        bead.addColorStop(1, `rgb(${rgbToken('shine')} / 0)`);
        ctx.fillStyle = bead;
        ctx.fillRect(px - 6, py - 6, 12, 12);
      });
      for (const n of scene.nodes) {
        const grow = arrived(n);
        if (grow <= 0) continue;
        const { x, y } = sway(n);
        const r = positions.get(n.id)!.r * grow;
        // What was learned lately blooms once as it arrives: a ring opening out.
        const since = age - bornOf(n);
        if (n.lit && since > 0 && since < 1.2) {
          ctx.strokeStyle = `rgb(${rgbToken(n.hue)} / ${0.6 * (1 - since / 1.2)})`;
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          ctx.arc(x, y, r * (1 + since * 2.2), 0, Math.PI * 2);
          ctx.stroke();
        }
        const breathe = 0.85 + Math.sin(t * 1.1 + n.phase) * 0.15;
        const w = weight(n.id);
        const halo = r * (n.lit ? 2.6 : 1.8) * breathe * Math.max(1, w);
        const glow = ctx.createRadialGradient(x, y, r * 0.2, x, y, halo);
        glow.addColorStop(
          0,
          `rgb(${rgbToken(n.hue)} / ${Math.min(0.5, (n.lit ? 0.32 : 0.14) * w)})`,
        );
        glow.addColorStop(1, `rgb(${rgbToken(n.hue)} / 0)`);
        ctx.fillStyle = glow;
        ctx.fillRect(x - halo, y - halo, halo * 2, halo * 2);
        ctx.fillStyle = `rgb(${rgbToken(n.hue)} / ${Math.min(1, (n.concept ? 0.85 : 0.75) * w)})`;
        ctx.beginPath();
        if (n.concept) ctx.arc(x, y, Math.max(2.5, r * 0.55), 0, Math.PI * 2);
        else ctx.roundRect(x - r * 0.5, y - r * 0.5, r, r, r * 0.3);
        ctx.fill();
      }
      ctx.globalCompositeOperation = 'source-over';
      ctx.globalAlpha = 1;
    },
    // Still, the one frame is drawn again when the trace changes; moving, every frame reads it.
    [scene, grownBefore, still ? traced : null],
    // Its sway and pulses are slow: twenty frames a second show them whole.
    { fps: 20 },
  );
  return (
    <canvas
      ref={canvas}
      className="graph-glance"
      aria-hidden="true"
      data-laid={layout ? '' : undefined}
      // How many nodes an answer being looked at lights (for the tests, and a look in devtools).
      data-traced={traced?.size}
    />
  );
}

/** The glance beside the thread: lit by the answer pointed at there (lib/answer-trace). */
export function TracedGraphGlance(props: Omit<Parameters<typeof GraphGlance>[0], 'tracing'>) {
  return <CosmicGraphGlance {...props} tracing={useAnswerTrace()} />;
}
