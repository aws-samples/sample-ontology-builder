import { useAmbient } from '../../components/useAmbient';
import { paintMarker, paintStrands } from '../../components/viz/strands';
import type { KnowledgeVersion } from '../../lib/knowledge';

const TEAL = '87 196 216';

/**
 * How the knowledge grew: checked metrics per version, as light (components/viz/strands).
 * It draws itself in from the left when it first shows, and marks the version in force.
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
      const pad = { x: 6, top: 10, bottom: 4 };
      const pts = values.map((v, i) => ({
        x: pad.x + (i / (values.length - 1)) * (width - pad.x * 2),
        y: pad.top + (1 - (v - min) / Math.max(max - min, 1)) * (height - pad.top - pad.bottom),
      }));
      const reveal = still ? 1 : Math.min(1, t / 1.2);
      paintStrands(ctx, pts, { rgb: TEAL, baseline: height, t, reveal, strands: 4, width: 1.6 });
      if (reveal >= 1) paintMarker(ctx, pts[pts.length - 1], TEAL, t);
    },
    [key],
    // A shimmer, not a motion to follow: twenty frames a second.
    { fps: 20 },
  );
  if (points.length < 2) return null;
  return <canvas ref={canvas} className="growth-strands" aria-hidden="true" />;
}
