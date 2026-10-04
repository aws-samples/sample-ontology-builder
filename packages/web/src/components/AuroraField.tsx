import { useAmbient, type Frame } from './useAmbient';

type Light = {
  rgb: string;
  x: number;
  y: number;
  rx: number;
  ry: number;
  alpha: number;
  period: number;
};

// The lights of the app's backdrop, as the static gradient had them (tokens.css), each
// drifting on its own slow orbit. Their sum stays under --backdrop-peak, which is what
// glass-contrast.test.ts measures text on glass against.
export const LIGHTS: Light[] = [
  { rgb: '83 156 158', x: 0.18, y: 0.74, rx: 0.58, ry: 0.62, alpha: 0.19, period: 47 },
  { rgb: '109 137 187', x: 0.82, y: 0.18, rx: 0.6, ry: 0.58, alpha: 0.18, period: 61 },
  { rgb: '184 202 209', x: 0.5, y: 0.48, rx: 0.42, ry: 0.5, alpha: 0.08, period: 73 },
  { rgb: '173 139 107', x: 0.94, y: 0.96, rx: 0.38, ry: 0.28, alpha: 0.07, period: 53 },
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

function paint({ ctx, width, height, t }: Frame) {
  ctx.fillStyle = '#0b1216';
  ctx.fillRect(0, 0, width, height);
  for (const light of LIGHTS) {
    const at = drift(light, t);
    const r = Math.max(width * light.rx, height * light.ry) * at.breathe;
    const cx = at.x * width;
    const cy = at.y * height;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.scale((width * light.rx) / r, (height * light.ry) / r);
    const glow = ctx.createRadialGradient(0, 0, 0, 0, 0, r);
    glow.addColorStop(0, `rgb(${light.rgb} / ${light.alpha})`);
    glow.addColorStop(0.72, `rgb(${light.rgb} / 0)`);
    ctx.fillStyle = glow;
    ctx.fillRect(-r, -r, r * 2, r * 2);
    ctx.restore();
  }
}

/**
 * The app's backdrop: soft lights drifting over the deep slate, slowly enough to be felt
 * rather than seen. Decoration only (aria-hidden); still for a reader who asks for less
 * motion.
 */
export function AuroraField() {
  // Each light moves about a pixel a second, and blurs into the next: eight frames a
  // second at half the pixels are the same picture at a fraction of the cost (and every
  // glass blur over it is recomputed only when it changes).
  const canvas = useAmbient(paint, [], { fps: 8, resolution: 0.5 });
  return <canvas ref={canvas} className="aurora-field" aria-hidden="true" />;
}
