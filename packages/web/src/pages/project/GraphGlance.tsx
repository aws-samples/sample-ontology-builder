import { useMemo } from 'react';
import { useAmbient, type Frame } from '../../components/useAmbient';
import { conceptGraph, layoutGraph } from '../../lib/concept-graph';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { laneOf } from '../../lib/knowledge-map';
import { growthOrder } from '../../lib/growth-order';

// The hues of the knowledge graph's kinds (as the full graph draws them): concepts in
// teal light, event tables warm, reference tables blue, the others teal; terms green.
const HUE = {
  concept: '87 196 216',
  event: '200 154 110',
  reference: '125 151 201',
  snapshot: '83 156 158',
  term: '193 215 168',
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

/**
 * The knowledge graph at a glance: the same concepts, tables and relations the full graph
 * has, laid out the same way, in the same hues. It grows into view as knowledge spreads,
 * from the most connected concept out along its relations (lib/growth-order), what was
 * learned lately arriving last and blooming. Grown, a pulse travels each relation now and
 * then. Decoration over counts said in words beside it (aria-hidden).
 */
export function GraphGlance({
  snapshot,
  recent,
}: {
  snapshot: KnowledgeSnapshot;
  recent?: Map<string, 'added' | 'changed'>;
}) {
  const scene = useMemo(() => {
    const layout = layoutGraph(conceptGraph(snapshot, snapshot.tables), snapshot.tables);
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
    return { nodes, edges, bounds: layout.bounds, grown };
  }, [snapshot, recent]);

  const canvas = useAmbient(
    ({ ctx, width, height, t, still }: Frame) => {
      const { bounds, grown } = scene;
      // Time since the graph began to grow; fully grown for a reader who asks for less motion.
      const age = still ? grown.done + 1 : t;
      const bornOf = (n: Placed) => grown.born.get(n.id) ?? 0;
      // How far a node has arrived (0..1): it grows in with a soft overshoot.
      const arrived = (n: Placed) => {
        const u = Math.min(1, Math.max(0, (age - bornOf(n)) / 0.45));
        return u === 0 ? 0 : 1 + 2.2 * (u - 1) ** 3 + 1.2 * (u - 1) ** 2;
      };
      const pad = 14;
      const k = Math.min((width - pad * 2) / bounds.width, (height - pad * 2) / bounds.height);
      const ox = (width - bounds.width * k) / 2 - bounds.x * k;
      const oy = (height - bounds.height * k) / 2 - bounds.y * k;
      // A slight drift, so the graph reads as alive rather than printed.
      const sway = (n: Placed) => ({
        x: ox + n.x * k + Math.sin(t * 0.35 + n.phase) * 1.6,
        y: oy + n.y * k + Math.cos(t * 0.28 + n.phase) * 1.3,
      });
      ctx.globalCompositeOperation = 'lighter';
      scene.edges.forEach((e, index) => {
        // An edge reaches out from the node known first to the one it brings, arriving with it.
        const [near, far] = grown.from[index] === 'a' ? [e.a, e.b] : [e.b, e.a];
        const reach = Math.min(1, Math.max(0, (age - (bornOf(far) - 0.3)) / 0.3));
        if (reach <= 0) return;
        const a = sway(near);
        const full = sway(far);
        const b = { x: a.x + (full.x - a.x) * reach, y: a.y + (full.y - a.y) * reach };
        const line = ctx.createLinearGradient(a.x, a.y, b.x, b.y);
        line.addColorStop(0, `rgb(${near.hue} / ${e.strong ? 0.34 : 0.16})`);
        line.addColorStop(1, `rgb(${far.hue} / ${e.strong ? 0.34 : 0.16})`);
        ctx.strokeStyle = line;
        ctx.lineWidth = e.strong ? 1.4 : 1;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();
        // The growing tip is bright, like a line being drawn.
        if (reach < 1) {
          const tip = ctx.createRadialGradient(b.x, b.y, 0, b.x, b.y, 5);
          tip.addColorStop(0, 'rgb(217 243 246 / 0.9)');
          tip.addColorStop(1, 'rgb(217 243 246 / 0)');
          ctx.fillStyle = tip;
          ctx.fillRect(b.x - 5, b.y - 5, 10, 10);
          return;
        }
        // Once grown, a pulse runs each relation now and then: what is known moving along
        // what joins it.
        if (age < grown.done + 0.4) return;
        const p = (t / 3.6 + e.phase) % 1;
        const px = a.x + (b.x - a.x) * p;
        const py = a.y + (b.y - a.y) * p;
        const bead = ctx.createRadialGradient(px, py, 0, px, py, 6);
        bead.addColorStop(0, `rgb(217 243 246 / ${0.55 * Math.sin(p * Math.PI)})`);
        bead.addColorStop(1, 'rgb(217 243 246 / 0)');
        ctx.fillStyle = bead;
        ctx.fillRect(px - 6, py - 6, 12, 12);
      });
      for (const n of scene.nodes) {
        const grow = arrived(n);
        if (grow <= 0) continue;
        const { x, y } = sway(n);
        const r = n.r * k * grow;
        // What was learned lately blooms once as it arrives: a ring opening out.
        const since = age - bornOf(n);
        if (n.lit && since > 0 && since < 1.2) {
          ctx.strokeStyle = `rgb(${n.hue} / ${0.6 * (1 - since / 1.2)})`;
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          ctx.arc(x, y, n.r * k * (1 + since * 2.2), 0, Math.PI * 2);
          ctx.stroke();
        }
        const breathe = 0.85 + Math.sin(t * 1.1 + n.phase) * 0.15;
        const halo = r * (n.lit ? 2.6 : 1.8) * breathe;
        const glow = ctx.createRadialGradient(x, y, r * 0.2, x, y, halo);
        glow.addColorStop(0, `rgb(${n.hue} / ${n.lit ? 0.4 : 0.18})`);
        glow.addColorStop(1, `rgb(${n.hue} / 0)`);
        ctx.fillStyle = glow;
        ctx.fillRect(x - halo, y - halo, halo * 2, halo * 2);
        ctx.fillStyle = `rgb(${n.hue} / ${n.concept ? 0.85 : 0.75})`;
        ctx.beginPath();
        if (n.concept) ctx.arc(x, y, Math.max(2.5, r * 0.55), 0, Math.PI * 2);
        else ctx.roundRect(x - r * 0.5, y - r * 0.5, r, r, r * 0.3);
        ctx.fill();
      }
      ctx.globalCompositeOperation = 'source-over';
    },
    [scene],
  );
  return <canvas ref={canvas} className="graph-glance" aria-hidden="true" />;
}
