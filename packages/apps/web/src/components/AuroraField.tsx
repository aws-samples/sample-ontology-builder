import { tokenKey } from '../lib/theme';
import { useAmbient, type Frame } from './useAmbient';

type Light = {
  x: number;
  y: number;
  rx: number;
  ry: number;
  period: number;
};

// Where the backdrop's lights rest and how they drift, each on its own slow orbit. Their
// colours and strengths are the theme's (--aurora-N-rgb / --aurora-N-alpha in tokens.css),
// which glass-contrast.test.ts measures text on glass against.
export const LIGHTS: Light[] = [
  { x: 0.18, y: 0.74, rx: 0.58, ry: 0.62, period: 47 },
  { x: 0.82, y: 0.18, rx: 0.6, ry: 0.58, period: 61 },
  { x: 0.5, y: 0.48, rx: 0.42, ry: 0.5, period: 73 },
  { x: 0.94, y: 0.96, rx: 0.38, ry: 0.28, period: 53 },
];

/** Where a light is at time t: a small ellipse around its home, never still, never fast. */
function drift(light: Light, t: number) {
  const phase = (t / light.period) * Math.PI * 2;
  return {
    x: light.x + Math.cos(phase) * 0.05,
    y: light.y + Math.sin(phase * 1.3) * 0.04,
    breathe: 1 + Math.sin(phase * 0.7) * 0.06,
  };
}

/** The theme's ground and lights, read from the page's tokens once per theme. */
type Colours = { ground: string; lights: { rgb: string; alpha: number }[] };
let read: { key: string; colours: Colours } | null = null;
function colours(): Colours {
  const key = tokenKey();
  if (read && read.key === key) return read.colours;
  const style = getComputedStyle(document.documentElement);
  const token = (name: string) => style.getPropertyValue(name).trim();
  const found: Colours = {
    ground: token('--aurora-ground') || '#0d1117',
    lights: LIGHTS.map((_, i) => ({
      rgb: token(`--aurora-${i + 1}-rgb`),
      alpha: Number(token(`--aurora-${i + 1}-alpha`)) || 0,
    })),
  };
  read = { key, colours: found };
  return found;
}

function paint({ ctx, width, height, t }: Frame) {
  const { ground, lights } = colours();
  ctx.fillStyle = ground;
  ctx.fillRect(0, 0, width, height);
  LIGHTS.forEach((light, i) => {
    const { rgb, alpha } = lights[i];
    if (!rgb || !alpha) return;
    const at = drift(light, t);
    const r = Math.max(width * light.rx, height * light.ry) * at.breathe;
    const cx = at.x * width;
    const cy = at.y * height;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.scale((width * light.rx) / r, (height * light.ry) / r);
    const glow = ctx.createRadialGradient(0, 0, 0, 0, 0, r);
    glow.addColorStop(0, `rgb(${rgb} / ${alpha})`);
    glow.addColorStop(0.72, `rgb(${rgb} / 0)`);
    ctx.fillStyle = glow;
    ctx.fillRect(-r, -r, r * 2, r * 2);
    ctx.restore();
  });
}

/**
 * The app's backdrop: soft lights drifting over the theme's ground, slowly enough to be
 * felt rather than seen. Decoration only (aria-hidden); still for a reader who asks for
 * less motion.
 */
export function AuroraField() {
  // Each light moves about a pixel a second, and blurs into the next: eight frames a
  // second at half the pixels are the same picture at a fraction of the cost (and every
  // glass blur over it is recomputed only when it changes).
  const canvas = useAmbient(paint, [], { fps: 8, resolution: 0.5 });
  return <canvas ref={canvas} className="aurora-field" aria-hidden="true" />;
}
