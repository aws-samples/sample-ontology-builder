import { readFileSync } from 'node:fs';
import { describe, expect, test } from 'vitest';
import { LIGHTS } from '../components/AuroraField';

// Text on glass, measured for each theme: the tint and every layer of light on it, over
// the backdrop at its lightest and its darkest. Tokens are read from tokens.css itself, so
// a change there that costs legibility fails here.
// Vitest runs in the package's directory.
const css = readFileSync('src/styles/tokens.css', 'utf8');
const block = (selector: string) => {
  const at = css.indexOf(`${selector} {`);
  if (at < 0) throw new Error(`no ${selector} in tokens.css`);
  return css.slice(at, css.indexOf('\n}', at));
};
// The dark theme is :root's own (and the shared palette); light overrides it.
const shared = block(':root');
const dark = block(":root,\n:root[data-theme='dark']");
const light = block(":root[data-theme='light']");
const themes = { dark: [dark, shared], light: [light, dark, shared] };

type RGB = [number, number, number];
const tokenIn = (blocks: string[]) => {
  const token = (name: string): string => {
    for (const b of blocks) {
      const found = b.match(new RegExp(`--${name}:\\s*([^;]+);`));
      if (!found) continue;
      const value = found[1].trim();
      const ref = value.match(/^var\(--([\w-]+)\)$/);
      return ref ? token(ref[1]) : value;
    }
    throw new Error(`no --${name} in tokens.css`);
  };
  return token;
};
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

describe.each(Object.entries(themes))('%s theme', (_, blocks) => {
  const token = tokenIn(blocks);
  // The backdrop at its two ends: the bare ground, and every light at its strongest all
  // over the same point (more than it ever is).
  const ground = hex(token('aurora-ground'));
  const lit = LIGHTS.reduce<RGB>(
    (under, _light, i) =>
      over(triplet(token(`aurora-${i + 1}-rgb`)), Number(token(`aurora-${i + 1}-alpha`)), under),
    ground,
  );

  test('text on glass keeps WCAG AA over the backdrop, lit by the pointer', () => {
    const glass = triplet(token('glass-rgb'));
    const edge = triplet(token('glass-edge-rgb'));
    const sheen = triplet(token('sheen-rgb'));
    for (const backdrop of [ground, lit]) {
      for (const alpha of [Number(token('glass-alpha')), Number(token('glass-alpha-strong'))]) {
        // The tint over the backdrop, the sheen at the top of the surface, the pointer's
        // highlight.
        const surface = over(sheen, 0.09, over(edge, 0.07, over(glass, alpha, backdrop)));
        for (const ink of ['ink', 'muted', 'link', 'brand']) {
          expect(
            contrast(hex(token(ink)), surface),
            `${ink} at tint ${alpha} over ${backdrop.map(Math.round).join(' ')}`,
          ).toBeGreaterThanOrEqual(4.5);
        }
      }
    }
  });

  test('text on the page ground keeps WCAG AA', () => {
    for (const ink of ['ink', 'muted', 'link', 'brand']) {
      for (const under of ['bg', 'surface', 'soft']) {
        expect(
          contrast(hex(token(ink)), hex(token(under))),
          `${ink} on ${under}`,
        ).toBeGreaterThanOrEqual(4.5);
      }
    }
  });
});

test('nothing read is smaller than 12px at the default size', () => {
  const sizes = [...css.matchAll(/--text-[\w-]+:\s*([^;]+);/g)].map(([, v]) => {
    const rem = v.match(/calc\(([\d.]+)rem \/ 14\)/);
    return rem ? Number(rem[1]) : Number(v.replace('rem', '')) * 14;
  });
  expect(Math.min(...sizes)).toBeGreaterThanOrEqual(12);
});
