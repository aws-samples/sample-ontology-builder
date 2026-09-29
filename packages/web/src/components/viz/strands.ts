/**
 * Lines drawn as light, truthfully. A series is one exact line through its points (the
 * mark read), and around it faint strands that take other curves between the same points:
 * every strand meets the line at each point, so the look of a ribbon of light never moves
 * a value. Below it, a curtain of hairlines falls to the baseline.
 */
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
    width = 2,
  }: {
    rgb: string;
    baseline: number;
    t?: number;
    reveal?: number;
    strands?: number;
    curtain?: boolean;
    width?: number;
  },
) {
  if (pts.length < 2) return;
  const right = pts[0].x + (pts[pts.length - 1].x - pts[0].x) * reveal;
  ctx.save();
  ctx.beginPath();
  ctx.rect(pts[0].x - 12, -1e4, right - pts[0].x + 12, 2e4);
  ctx.clip();
  ctx.globalCompositeOperation = 'lighter';

  if (curtain) {
    // The curtain: hairlines from the line to the baseline, fading down.
    const step = 3;
    for (let x = pts[0].x; x <= right; x += step) {
      const i = Math.min(pts.length - 2, pts.findIndex((p, j) => j > 0 && p.x >= x) - 1);
      const [a, b] = [pts[Math.max(0, i)], pts[Math.max(1, i + 1)]];
      const y = a.y + ((b.y - a.y) * (x - a.x)) / Math.max(b.x - a.x, 1e-6);
      const fall = ctx.createLinearGradient(0, y, 0, baseline);
      const shimmer = 0.11 + 0.05 * Math.sin(x * 0.08 + t * 1.4);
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

  // The strands: curves of other tensions through the same points, faint and shifting.
  for (let s = 0; s < strands; s++) {
    const tension = 0.4 + s * 0.35 + Math.sin(t * 0.6 + s) * 0.15;
    ctx.strokeStyle = `rgb(${rgb} / ${0.1 + (0.05 * (strands - s)) / strands})`;
    ctx.lineWidth = 1;
    ctx.beginPath();
    curveThrough(ctx, pts, tension);
    ctx.stroke();
  }

  // The glow under the line, then the line itself: the mark that is read.
  ctx.strokeStyle = `rgb(${rgb} / 0.28)`;
  ctx.lineWidth = width * 4;
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  ctx.filter = 'blur(4px)';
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
  surface = '#0f181d',
) {
  const pulse = (t % 2.4) / 2.4;
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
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
