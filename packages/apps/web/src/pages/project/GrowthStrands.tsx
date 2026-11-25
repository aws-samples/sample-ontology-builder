import { useAmbient } from '../../components/useAmbient';
import { paintStrands } from '../../components/viz/strands';
import type { KnowledgeVersion } from '../../lib/knowledge';
import { rgbToken } from '../../lib/theme';

// The theme's: the strands in its glow, the current version in the accent's trace light.
const TEAL = () => rgbToken('glow');
const GOLD = () => rgbToken('trace-line');

/**
 * How the knowledge grew: checked metrics per version, as light (components/viz/strands).
 * A quiet constellation of actual version values, with the current version in the accent's light.
 * It draws itself in from the left; decoration never moves or smooths a measured value.
 * The numbers are said beside it in words; this is aria-hidden.
 */
export function GrowthStrands({ versions }: { versions: KnowledgeVersion[] }) {
  const points = [...versions].sort((a, b) => a.version - b.version);
  const values = points.map((v) => v.valid_metrics);
  const key = values.join(',');
  const canvas = useAmbient(
    ({ ctx, width, height, t, still }) => {
      if (points.length < 2) return;
      const max = Math.max(...values, 1);
      const min = Math.min(...values, 0);
      const pad = { x: 8, top: 10, bottom: 8 };
      const pts = values.map((v, i) => ({
        x: pad.x + (i / (values.length - 1)) * (width - pad.x * 2),
        y: pad.top + (1 - (v - min) / Math.max(max - min, 1)) * (height - pad.top - pad.bottom),
      }));
      const reveal = still ? 1 : Math.min(1, t / 1.2);
      ctx.save();
      ctx.globalAlpha = 0.72;
      paintStrands(ctx, pts, {
        rgb: TEAL(),
        baseline: height,
        t,
        reveal,
        strands: 0,
        curtain: false,
        width: 1,
      });
      ctx.restore();

      // Sparse stars on the measured line, with no oscillating strands or radiating rings.
      const step = Math.max(1, Math.ceil(pts.length / 8));
      const peak = values.indexOf(max);
      const right = pts[0].x + (pts[pts.length - 1].x - pts[0].x) * reveal;
      pts.forEach((point, index) => {
        const latest = index === pts.length - 1;
        if (point.x > right || (!latest && index !== peak && index % step !== 0)) return;
        const rgb = latest ? GOLD() : TEAL();
        const halo = latest ? 7 : 4;
        const light = latest ? 0.22 : 0.12;
        const glow = ctx.createRadialGradient(point.x, point.y, 0, point.x, point.y, halo);
        glow.addColorStop(0, `rgb(${rgb} / ${light})`);
        glow.addColorStop(1, `rgb(${rgb} / 0)`);
        ctx.fillStyle = glow;
        ctx.fillRect(point.x - halo, point.y - halo, halo * 2, halo * 2);
        ctx.fillStyle = `rgb(${rgb} / ${latest ? 0.82 : 0.6})`;
        ctx.beginPath();
        ctx.arc(point.x, point.y, latest ? 1.8 : 1, 0, Math.PI * 2);
        ctx.fill();
      });
    },
    [key],
    // The reveal is gentle; the settled values and their markers remain still.
    { fps: 20 },
  );
  if (points.length < 2) return null;
  return <canvas ref={canvas} className="growth-strands" aria-hidden="true" />;
}
