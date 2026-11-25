/**
 * Lines drawn as light, truthfully. A series is one exact line through its points (the
 * mark read), and around it a braid of faint strands that swing off it between points and
 * meet it again at each one, so the look of a ribbon of light never moves a value. Below
 * it, a curtain of hairlines falls to the baseline.
 */
import { glowComposite, rgbToken } from '../../lib/theme';
export type Pt = { x: number; y: number };

/** A Catmull-Rom curve through the points, of the given tension (0: straight lines). */
export function curveThrough(ctx: CanvasRenderingContext2D, pts: Pt[], tension: number) {
  if (!pts.length) return;
  ctx.moveTo(pts[0].x, pts[0].y);
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] ?? pts[i];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[i + 2] ?? p2;
    const c1 = { x: p1.x + ((p2.x - p0.x) * tension) / 6, y: p1.y + ((p2.y - p0.y) * tension) / 6 };
    const c2 = { x: p2.x - ((p3.x - p1.x) * tension) / 6, y: p2.y - ((p3.y - p1.y) * tension) / 6 };
    ctx.bezierCurveTo(c1.x, c1.y, c2.x, c2.y, p2.x, p2.y);
  }
}

/**
 * One series as light. `reveal` (0..1) draws it from the left as it arrives; `t` moves
 * the strands' shimmer. The exact line is linear between points: what is read is never
 * a curve's overshoot.
 */
export function paintStrands(
  ctx: CanvasRenderingContext2D,
  pts: Pt[],
  {
    rgb,
    baseline,
    t = 0,
    reveal = 1,
    strands = 5,
    curtain = true,
    curtainAlpha = 0.11,
    width = 2,
  }: {
    rgb: string;
    baseline: number;
    t?: number;
    reveal?: number;
    strands?: number;
    curtain?: boolean;
    /** How bright the curtain is at the line; fainter when several series share a chart. */
    curtainAlpha?: number;
    width?: number;
  },
) {
  if (pts.length < 2) return;
  const right = pts[0].x + (pts[pts.length - 1].x - pts[0].x) * reveal;
  ctx.save();
  ctx.beginPath();
  // Drawn in, the line is cut at the reveal; drawn, its ends and glow are whole.
  ctx.rect(pts[0].x - 12, -1e4, right - pts[0].x + (reveal >= 1 ? 24 : 12), 2e4);
  ctx.clip();
  ctx.globalCompositeOperation = glowComposite();

  if (curtain) {
    // The curtain: hairlines from the line to the baseline, fading down.
    const step = 3;
    for (let x = pts[0].x; x <= right; x += step) {
      const i = Math.min(pts.length - 2, pts.findIndex((p, j) => j > 0 && p.x >= x) - 1);
      const [a, b] = [pts[Math.max(0, i)], pts[Math.max(1, i + 1)]];
      const y = a.y + ((b.y - a.y) * (x - a.x)) / Math.max(b.x - a.x, 1e-6);
      const fall = ctx.createLinearGradient(0, y, 0, baseline);
      const shimmer = curtainAlpha * (1 + 0.45 * Math.sin(x * 0.08 + t * 1.4));
      fall.addColorStop(0, `rgb(${rgb} / ${shimmer})`);
      fall.addColorStop(1, `rgb(${rgb} / 0)`);
      ctx.strokeStyle = fall;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(x, baseline);
      ctx.stroke();
    }
  }

  // The strands: a braid around the line. Each leaves a point, swings off the line and
  // back by a sine that is 0 at both ends of the step, so every strand meets the line at
  // every value and none is ever where a value is not. The swing breathes with time.
  for (let s = 0; s < strands; s++) {
    const amplitude = 3 + (s * 9) / Math.max(strands - 1, 1);
    const phase = s * 2.1;
    ctx.strokeStyle = `rgb(${rgb} / ${0.07 + (0.12 * (strands - s)) / strands})`;
    ctx.lineWidth = s === 0 ? 1.2 : 0.8;
    ctx.beginPath();
    ctx.moveTo(pts[0].x, pts[0].y);
    for (let i = 0; i < pts.length - 1; i++) {
      const [a, b] = [pts[i], pts[i + 1]];
      const swing = amplitude * Math.sin(t * (0.55 + s * 0.13) + phase + i * 1.3);
      for (let k = 1; k <= 14; k++) {
        const u = k / 14;
        ctx.lineTo(a.x + (b.x - a.x) * u, a.y + (b.y - a.y) * u + swing * Math.sin(Math.PI * u));
      }
    }
    ctx.stroke();
  }

  // The glow under the line, then the line itself: the mark that is read.
  ctx.strokeStyle = `rgb(${rgb} / 0.38)`;
  ctx.lineWidth = width * 5;
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  ctx.filter = 'blur(7px)';
  ctx.beginPath();
  curveThrough(ctx, pts, 0);
  ctx.stroke();
  ctx.filter = 'none';
  ctx.globalCompositeOperation = 'source-over';
  ctx.strokeStyle = `rgb(${rgb})`;
  ctx.lineWidth = width;
  ctx.beginPath();
  curveThrough(ctx, pts, 0);
  ctx.stroke();
  ctx.restore();
}

/** A point marked as the one that matters (the latest, the peak): a core and a ring. */
export function paintMarker(
  ctx: CanvasRenderingContext2D,
  p: Pt,
  rgb: string,
  t = 0,
  surface = `rgb(${rgbToken('surface')})`,
) {
  const pulse = (t % 2.4) / 2.4;
  ctx.save();
  ctx.globalCompositeOperation = glowComposite();
  ctx.strokeStyle = `rgb(${rgb} / ${0.5 * (1 - pulse)})`;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.arc(p.x, p.y, 5 + pulse * 10, 0, Math.PI * 2);
  ctx.stroke();
  ctx.globalCompositeOperation = 'source-over';
  // A 2px ring of the surface keeps the marker apart from the line under it.
  ctx.fillStyle = surface;
  ctx.beginPath();
  ctx.arc(p.x, p.y, 6, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = `rgb(${rgb})`;
  ctx.beginPath();
  ctx.arc(p.x, p.y, 4, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
}
