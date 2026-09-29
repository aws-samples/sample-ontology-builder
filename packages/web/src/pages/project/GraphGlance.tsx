import { useMemo } from 'react';
import { useAmbient, type Frame } from '../../components/useAmbient';
import { conceptGraph, layoutGraph } from '../../lib/concept-graph';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { laneOf } from '../../lib/knowledge-map';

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
 * The knowledge graph in miniature, as light: the same concepts, tables and relations the
 * full graph has, laid out the same way. Each node glows in its kind's hue and breathes;
 * a pulse of light travels each relation, from table to concept. What changed lately
 * burns brighter. Decoration over counts said in words beside it (aria-hidden).
 */
export function Constellation({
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
    return { nodes, edges, bounds: layout.bounds };
  }, [snapshot, recent]);

  const canvas = useAmbient(
    ({ ctx, width, height, t }: Frame) => {
      const { bounds } = scene;
      const pad = 14;
      const k = Math.min((width - pad * 2) / bounds.width, (height - pad * 2) / bounds.height);
      const ox = (width - bounds.width * k) / 2 - bounds.x * k;
      const oy = (height - bounds.height * k) / 2 - bounds.y * k;
      // A slow sway, as if the constellation hung in water.
      const sway = (n: Placed) => ({
        x: ox + n.x * k + Math.sin(t * 0.35 + n.phase) * 1.6,
        y: oy + n.y * k + Math.cos(t * 0.28 + n.phase) * 1.3,
      });
      ctx.globalCompositeOperation = 'lighter';
      for (const e of scene.edges) {
        const [a, b] = [sway(e.a), sway(e.b)];
        const line = ctx.createLinearGradient(a.x, a.y, b.x, b.y);
        line.addColorStop(0, `rgb(${e.a.hue} / ${e.strong ? 0.34 : 0.16})`);
        line.addColorStop(1, `rgb(${e.b.hue} / ${e.strong ? 0.34 : 0.16})`);
        ctx.strokeStyle = line;
        ctx.lineWidth = e.strong ? 1.4 : 1;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();
        // The pulse: a bead of light running the relation once every few seconds.
        const p = (t / 3.6 + e.phase) % 1;
        const px = a.x + (b.x - a.x) * p;
        const py = a.y + (b.y - a.y) * p;
        const bead = ctx.createRadialGradient(px, py, 0, px, py, 6);
        bead.addColorStop(0, `rgb(217 243 246 / ${0.55 * Math.sin(p * Math.PI)})`);
        bead.addColorStop(1, 'rgb(217 243 246 / 0)');
        ctx.fillStyle = bead;
        ctx.fillRect(px - 6, py - 6, 12, 12);
      }
      for (const n of scene.nodes) {
        const { x, y } = sway(n);
        const r = n.r * k;
        const breathe = 0.85 + Math.sin(t * 1.1 + n.phase) * 0.15;
        const halo = r * (n.lit ? 4.2 : 3) * breathe;
        const glow = ctx.createRadialGradient(x, y, r * 0.2, x, y, halo);
        glow.addColorStop(0, `rgb(${n.hue} / ${n.lit ? 0.55 : 0.32})`);
        glow.addColorStop(1, `rgb(${n.hue} / 0)`);
        ctx.fillStyle = glow;
        ctx.fillRect(x - halo, y - halo, halo * 2, halo * 2);
        ctx.fillStyle = `rgb(${n.hue} / ${n.concept ? 0.85 : 0.75})`;
        ctx.beginPath();
        if (n.concept) ctx.arc(x, y, Math.max(2.5, r * 0.55), 0, Math.PI * 2);
        else ctx.roundRect(x - r * 0.5, y - r * 0.5, r, r, r * 0.3);
        ctx.fill();
        // A bright core, like a star seen through thin air.
        ctx.fillStyle = `rgb(240 252 255 / ${n.concept ? 0.8 : 0.45})`;
        ctx.beginPath();
        ctx.arc(x, y, Math.max(1, r * 0.16), 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalCompositeOperation = 'source-over';
    },
    [scene],
  );
  return <canvas ref={canvas} className="constellation" aria-hidden="true" />;
}
