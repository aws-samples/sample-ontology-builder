/**
 * The data hues as canvas draws them, the same as tokens.css --viz-1..4 and --viz-single
 * (palette.test.ts holds them equal). Four series at most, in this order, the color
 * following the series, never its rank: validated all-pairs on the dark surface with the
 * dataviz validator (CVD ΔE 9.4, normal 17.1, contrast ≥ 3:1).
 */
export const SERIES_RGB = ['0 114 178', '217 89 38', '25 158 112', '144 133 233'] as const;

/** One series has no other to be told apart from: it takes the brand's light. */
export const SINGLE_RGB = '87 196 216';

export const hueOf = (index: number, count: number) =>
  count === 1 ? SINGLE_RGB : SERIES_RGB[index % SERIES_RGB.length];
