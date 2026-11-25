import * as THREE from 'three';
import type { ColumnRole } from '../../lib/knowledge';
import { themeToken, tokenKey } from '../../lib/theme';

/**
 * The theme's scene colours (tokens.css --scene-*), as colours a renderer reads. Read once
 * per theme: a scene built after the theme changes is drawn in the new one (the dioramas
 * rebuild on it).
 */
export type ScenePalette = {
  ground: THREE.Color;
  edge: THREE.Color;
  lit: THREE.Color;
  row: THREE.Color;
  idle: THREE.Color;
  warning: THREE.Color;
  kind: Record<ColumnRole | 'metric', THREE.Color>;
  tones: THREE.Color[];
};

const KIND_NAMES: (ColumnRole | 'metric')[] = [
  'identifier',
  'time',
  'measure',
  'code',
  'dimension',
  'attribute',
  'other',
  'metric',
];

let read: { key: string; palette: ScenePalette } | null = null;

export function scenePalette(): ScenePalette {
  const key = tokenKey();
  if (read && read.key === key) return read.palette;
  // Outside a page (tests) every token is empty: grey, never a throw.
  const colour = (name: string) => new THREE.Color(themeTokenOr(`--scene-${name}`) || '#808080');
  const palette: ScenePalette = {
    ground: colour('ground'),
    edge: colour('edge'),
    lit: colour('lit'),
    row: colour('row'),
    idle: colour('kind-other'),
    warning: colour('warning'),
    kind: Object.fromEntries(
      KIND_NAMES.map((k) => [k, colour(`kind-${k}`)]),
    ) as ScenePalette['kind'],
    tones: Array.from({ length: 8 }, (_, i) => colour(`tone-${i + 1}`)),
  };
  read = { key, palette };
  return palette;
}

function themeTokenOr(name: string): string {
  return typeof document === 'undefined' ? '' : themeToken(name);
}
