import { readFileSync } from 'node:fs';
import { expect, test } from 'vitest';
import { SERIES_RGB } from './palette';

// The canvas draws these as triplets; tokens.css names them as hex. They are one palette.
const css = readFileSync('src/styles/tokens.css', 'utf8');
const hexOf = (rgb: string) =>
  '#' +
  rgb
    .split(' ')
    .map((c) => Number(c).toString(16).padStart(2, '0'))
    .join('');
const token = (name: string, from = css) =>
  from.match(new RegExp(`--${name}:\\s*(#[0-9a-f]{6});`))?.[1];

test('the canvas palette is the validated one in tokens.css, in the same order', () => {
  expect(SERIES_RGB.map(hexOf)).toEqual([1, 2, 3, 4].map((i) => token(`viz-${i}`)));
});

test("one series' hue is the same colour as a triplet and as hex, in each theme", () => {
  for (const selector of [":root[data-theme='dark']", ":root[data-theme='light']"]) {
    const at = css.indexOf(`${selector} {`);
    const block = css.slice(at, css.indexOf('\n}', at));
    const rgb = block.match(/--viz-single-rgb:\s*([\d ]+);/)?.[1];
    expect(rgb, selector).toBeDefined();
    expect(hexOf(rgb!), selector).toBe(token('viz-single', block));
  }
});
