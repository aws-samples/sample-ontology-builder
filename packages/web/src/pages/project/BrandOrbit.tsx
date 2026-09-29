import { useAmbient, type Frame } from '../../components/useAmbient';

const TEAL = '87 196 216';
const PEARL = '217 243 246';

/** An ellipse tilted in the plane of the screen, as the path a bead of light runs. */
function orbitPoint(cx: number, cy: number, rx: number, ry: number, tilt: number, a: number) {
  const [x, y] = [Math.cos(a) * rx, Math.sin(a) * ry];
  return {
    x: cx + x * Math.cos(tilt) - y * Math.sin(tilt),
    y: cy + x * Math.sin(tilt) + y * Math.cos(tilt),
  };
}

function paint({ ctx, width, height, t }: Frame) {
  const cx = width / 2;
  const cy = height / 2;
  const r = Math.min(width, height) / 2 - 6;
  ctx.globalCompositeOperation = 'lighter';

  // The gauge: a ring of ticks, every sixth longer, turning very slowly.
  const turn = t * 0.05;
  for (let i = 0; i < 72; i++) {
    const a = (i / 72) * Math.PI * 2 + turn;
    const long = i % 6 === 0;
    const [r0, r1] = [r - (long ? 9 : 5), r];
    ctx.strokeStyle = `rgb(${PEARL} / ${long ? 0.28 : 0.12})`;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0);
    ctx.lineTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
    ctx.stroke();
  }
  // A sweep of light going round the gauge.
  const sweep = t * 0.6;
  const arc = ctx.createConicGradient(sweep, cx, cy);
  arc.addColorStop(0, `rgb(${TEAL} / 0.35)`);
  arc.addColorStop(0.12, `rgb(${TEAL} / 0)`);
  arc.addColorStop(1, `rgb(${TEAL} / 0)`);
  ctx.strokeStyle = arc;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(cx, cy, r - 14, 0, Math.PI * 2);
  ctx.stroke();

  // Two tilted orbits, each with beads of light running them.
  const orbits = [
    { rx: r * 0.78, ry: r * 0.3, tilt: -0.5, speed: 0.5, beads: 3 },
    { rx: r * 0.7, ry: r * 0.24, tilt: 0.75, speed: -0.36, beads: 2 },
  ];
  for (const o of orbits) {
    ctx.strokeStyle = `rgb(${TEAL} / 0.12)`;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let k = 0; k <= 64; k++) {
      const p = orbitPoint(cx, cy, o.rx, o.ry, o.tilt, (k / 64) * Math.PI * 2);
      if (k) ctx.lineTo(p.x, p.y);
      else ctx.moveTo(p.x, p.y);
    }
    ctx.stroke();
    for (let b = 0; b < o.beads; b++) {
      const a = t * o.speed + (b / o.beads) * Math.PI * 2;
      const p = orbitPoint(cx, cy, o.rx, o.ry, o.tilt, a);
      // In front of the mark the bead is bright, behind it dim.
      const front = Math.sin(a) > 0 ? 1 : 0.35;
      const glow = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, 9);
      glow.addColorStop(0, `rgb(${PEARL} / ${0.9 * front})`);
      glow.addColorStop(0.3, `rgb(${TEAL} / ${0.5 * front})`);
      glow.addColorStop(1, `rgb(${TEAL} / 0)`);
      ctx.fillStyle = glow;
      ctx.fillRect(p.x - 9, p.y - 9, 18, 18);
    }
  }
  ctx.globalCompositeOperation = 'source-over';
}

/**
 * The brand mark held in light, where a project's conversation begins: a slow gauge, a
 * sweep going round it, beads running two tilted orbits. Decoration (aria-hidden), still
 * for a reader who asks for less motion.
 */
export function BrandOrbit() {
  const canvas = useAmbient(paint);
  return (
    <span className="brand-orbit" aria-hidden="true">
      <canvas ref={canvas} />
      <img src="/brand-mark.svg" alt="" />
    </span>
  );
}
