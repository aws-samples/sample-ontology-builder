import { readFileSync } from 'node:fs';
import { expect, test } from 'vitest';
import { LIGHTS } from '../components/AuroraField';

// Text on glass, measured: the tint and every layer of light on it, over the brightest
// the backdrop can be. Tokens are read from tokens.css itself, so a change there that
// costs legibility fails here.
// Vitest runs in the package's directory.
const css = readFileSync('src/styles/tokens.css', 'utf8');
const token = (name: string) => {
  const found = css.match(new RegExp(`--${name}:\\s*([^;]+);`));
  if (!found) throw new Error(`no --${name} in tokens.css`);
  return found[1].trim();
};
type RGB = [number, number, number];
const hex = (h: string): RGB => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)) as RGB;
const triplet = (s: string): RGB => s.split(/\s+/).map(Number) as RGB;
const over = (top: RGB, alpha: number, under: RGB): RGB =>
  top.map((c, i) => c * alpha + under[i] * (1 - alpha)) as RGB;
const luminance = (rgb: RGB) => {
  const [r, g, b] = rgb.map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a: RGB, b: RGB) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};

test('the backdrop never gets brighter than the peak glass is measured against', () => {
  // Every light at its brightest, all over the same point: brighter than it ever is.
  const worst = LIGHTS.reduce<RGB>(
    (under, l) => over(triplet(l.rgb), l.alpha, under),
    hex(token('bg')),
  );
  expect(luminance(worst)).toBeLessThanOrEqual(luminance(hex(token('backdrop-peak'))));
});

test('text on glass keeps WCAG AA over the brightest backdrop, lit by the pointer', () => {
  const peak = hex(token('backdrop-peak'));
  const glass = triplet(token('glass-rgb'));
  const edge = triplet(token('glass-edge-rgb'));
  const shine = triplet(token('shine-rgb'));
  for (const alpha of [Number(token('glass-alpha')), Number(token('glass-alpha-strong'))]) {
    // The tint over the peak, the sheen at the top of the surface, the pointer's highlight.
    const surface = over(shine, 0.09, over(edge, 0.07, over(glass, alpha, peak)));
    for (const ink of ['ink', 'muted', 'link', 'brand']) {
      expect(contrast(hex(token(ink)), surface), `${ink} at tint ${alpha}`).toBeGreaterThanOrEqual(
        4.5,
      );
    }
  }
});

test('nothing read is smaller than 12px at the default size', () => {
  const sizes = [...css.matchAll(/--text-[\w-]+:\s*([^;]+);/g)].map(([, v]) => {
    const rem = v.match(/calc\(([\d.]+)rem \/ 14\)/);
    return rem ? Number(rem[1]) : Number(v.replace('rem', '')) * 14;
  });
  expect(Math.min(...sizes)).toBeGreaterThanOrEqual(12);
});
