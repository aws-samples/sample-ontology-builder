import * as THREE from 'three';
import type { Flight, Place } from '../../components/diorama/atoms';
import type {
  ColumnKnowledge,
  ColumnRole,
  ConceptKnowledge,
  JoinKnowledge,
  MetricKnowledge,
  TableKnowledge,
} from '../../lib/knowledge';
import { laneOf, type Lane } from '../../lib/knowledge-map';

/**
 * The knowledge as a model on a table: each column a slab, each table the tower its
 * columns make, each metric a block on its table. Four ways of looking at the same
 * pieces, each a place for every one of them:
 * - model: the towers in lanes (events, daily states, reference), as the map has them;
 * - relations: everything but the keys turned to glass, the joins arched between them,
 *   what a person should check outlined;
 * - concepts: the pieces lifted to the layer of the business thing they are about;
 * - inventory: every piece sorted into a cell of its kind, counted.
 */

export type DioramaMode = 'model' | 'relations' | 'concepts' | 'inventory';
export const MODES: DioramaMode[] = ['model', 'relations', 'concepts', 'inventory'];

export type Atom = {
  key: string;
  table: TableKnowledge;
  column?: ColumnKnowledge;
  metric?: MetricKnowledge;
};

export type Tower = {
  table: TableKnowledge;
  lane: Lane;
  x: number;
  z: number;
  w: number;
  top: number;
};
export type Arc = { join: JoinKnowledge; from: number; to: number; weak: boolean };
export type Layer = {
  key: string;
  label: string;
  color: THREE.Color;
  y: number;
  atoms: number;
  tables: number;
};
export type Cell = {
  kind: ColumnRole | 'metric';
  x: number;
  z: number;
  size: number;
  count: number;
};
export type Check = {
  kind: 'unverifiedKey' | 'weakJoin' | 'invalidMetric' | 'conceptReview' | 'proposal';
  count: number;
};

const SLAB = 4.6;
const SLAB_GAP = 1.1;
const CELL = 50;
const LANE_GAP = 80;
const LAYER_GAP = 60;
const TALLEST = 150;
const INVENTORY_COLUMNS = 4;

// The palette of tokens.css, as colours a renderer reads.
export const TONE = {
  ground: new THREE.Color('#182329'),
  edge: new THREE.Color('#aed7de'),
  warning: new THREE.Color('#f6c76f'),
  link: new THREE.Color('#9dc9d4'),
  weak: new THREE.Color('#f6c76f'),
};
const ROLE: Record<ColumnRole | 'metric', THREE.Color> = {
  identifier: new THREE.Color('#9dc9d4'),
  time: new THREE.Color('#6d89bb'),
  measure: new THREE.Color('#d2a678'),
  code: new THREE.Color('#539c9e'),
  dimension: new THREE.Color('#7fb3a3'),
  attribute: new THREE.Color('#b8cad1'),
  other: new THREE.Color('#5e727a'),
  metric: new THREE.Color('#e7c98f'),
};
export const KINDS: (ColumnRole | 'metric')[] = [
  'identifier',
  'time',
  'measure',
  'code',
  'dimension',
  'attribute',
  'other',
  'metric',
];
const CONCEPT_TONES = [
  '#9dc9d4',
  '#d2a678',
  '#8fb0e0',
  '#7fb3a3',
  '#c7a0c8',
  '#e0b36d',
  '#a3c97f',
  '#d98f8f',
].map((c) => new THREE.Color(c));
const BOTTOM: Record<ColumnRole, number> = {
  identifier: 0,
  time: 1,
  code: 2,
  dimension: 3,
  attribute: 4,
  measure: 5,
  other: 6,
};

export type Diorama = {
  atoms: Atom[];
  towers: Tower[];
  arcs: Arc[];
  layers: Layer[];
  cells: Cell[];
  checks: Check[];
  place: (mode: DioramaMode, i: number, layer?: string) => Place;
  flight: (from: DioramaMode, to: DioramaMode) => Flight;
  view: (mode: DioramaMode, layer?: string) => { target: THREE.Vector3; size: number };
  /** The layer each atom is in, in concepts (an index into `layers`, -1: none). */
  layerOf: number[];
  /** Whether an atom is a key the joins or the tables' grain read (relations). */
  keyed: boolean[];
};

export function diorama(
  tables: TableKnowledge[],
  joins: JoinKnowledge[],
  metrics: MetricKnowledge[],
  concepts: ConceptKnowledge[],
  /** What waits for a person, as the knowledge panel counts it. */
  waiting: { concepts: number; proposals: number } = { concepts: 0, proposals: 0 },
): Diorama {
  // Model: lanes of towers, as the map's lanes are.
  const lanes: Lane[] = ['event', 'snapshot', 'reference'];
  const towers: Tower[] = [];
  let laneX = 0;
  for (const lane of lanes) {
    const own = tables
      .filter((t) => laneOf(t) === lane)
      .sort((a, b) => (b.rows ?? 0) - (a.rows ?? 0) || a.id.localeCompare(b.id));
    if (!own.length) continue;
    const across = Math.max(1, Math.ceil(Math.sqrt(own.length / 2)));
    own.forEach((table, n) => {
      const w = 14 + 12 * Math.min(Math.log10((table.rows ?? 0) + 1) / 9, 1);
      towers.push({
        table,
        lane,
        x: laneX + (n % across) * CELL,
        z: Math.floor(n / across) * CELL,
        w,
        top: 0,
      });
    });
    laneX += across * CELL + LANE_GAP;
  }
  // Centred on the origin.
  const span = bounds(towers.map((t) => [t.x, t.z]));
  for (const t of towers) {
    t.x -= span.cx;
    t.z -= span.cz;
  }
  const towerOf = new Map(towers.map((t) => [t.table.id, t]));

  const atoms: Atom[] = [];
  const model: Place[] = [];
  for (const tower of towers) {
    const columns = [...tower.table.columns].sort(
      (a, b) => (BOTTOM[a.role] ?? 9) - (BOTTOM[b.role] ?? 9),
    );
    // A wide table's slabs are thinner, so no tower stands taller than the model is wide.
    const step = Math.min(SLAB + SLAB_GAP, TALLEST / Math.max(columns.length, 1));
    const slab = step * (SLAB / (SLAB + SLAB_GAP));
    columns.forEach((column, n) => {
      atoms.push({ key: `${tower.table.id}.${column.name}`, table: tower.table, column });
      model.push({
        x: tower.x,
        y: slab / 2 + n * step,
        z: tower.z,
        w: tower.w,
        h: slab,
        d: tower.w,
        color: ROLE[column.role] ?? ROLE.other,
        alpha: 1,
      });
    });
    tower.top = columns.length * step;
    const own = metrics.filter((m) => m.table === tower.table.id);
    own.forEach((metric, n) => {
      const size = 5;
      const across = Math.max(1, Math.floor(tower.w / (size + 1.5)));
      atoms.push({ key: `metric:${metric.id}`, table: tower.table, metric });
      model.push({
        x: tower.x - tower.w / 2 + size / 2 + 1 + (n % across) * (size + 1.5),
        y: tower.top + size / 2 + Math.floor(n / across) * (size + 1.5),
        z: tower.z - tower.w / 2 + size / 2 + 1,
        w: size,
        h: size,
        d: size,
        color: ROLE.metric,
        alpha: metric.status === 'valid' ? 1 : 0.55,
      });
    });
  }
  const index = new Map(atoms.map((a, i) => [a.key, i]));

  // Relations: the joins between the columns they pair.
  const arcs: Arc[] = [];
  const keyed = atoms.map(() => false);
  for (const join of joins) {
    for (const [child, parent] of join.pairs) {
      const from = index.get(`${join.child_table}.${child}`);
      const to = index.get(`${join.parent_table}.${parent}`);
      if (from === undefined || to === undefined) continue;
      keyed[from] = keyed[to] = true;
      arcs.push({ join, from, to, weak: join.coverage !== null && join.coverage < 0.95 });
    }
  }
  atoms.forEach((a, i) => {
    if (a.column && a.table.key_columns.includes(a.column.name)) keyed[i] = true;
  });
  const checks: Check[] = [
    {
      kind: 'unverifiedKey',
      count: towers.filter((t) => t.table.key_columns.length && !t.table.key_verified).length,
    },
    { kind: 'weakJoin', count: new Set(arcs.filter((a) => a.weak).map((a) => a.join.id)).size },
    {
      kind: 'invalidMetric',
      count: metrics.filter((m) => towerOf.has(m.table) && m.status !== 'valid').length,
    },
    { kind: 'conceptReview', count: waiting.concepts },
    { kind: 'proposal', count: waiting.proposals },
  ];

  // Concepts: a layer for each business thing, holding the pieces about it.
  const shown = new Set(towers.map((t) => t.table.id));
  const ranked = concepts
    .filter((c) => c.bindings.some((b) => shown.has(b.table)))
    .sort((a, b) => b.bindings.length - a.bindings.length || a.name.localeCompare(b.name));
  const conceptOfColumn = new Map<string, number>();
  const conceptOfTable = new Map<string, number>();
  ranked.forEach((c, k) => {
    for (const b of c.bindings) {
      for (const col of b.columns) {
        const key = `${b.table}.${col}`;
        if (!conceptOfColumn.has(key)) conceptOfColumn.set(key, k);
      }
      if (b.identity && !conceptOfTable.has(b.table)) conceptOfTable.set(b.table, k);
    }
  });
  const layerOf = atoms.map((a) => {
    const own = a.column ? conceptOfColumn.get(a.key) : undefined;
    return own ?? conceptOfTable.get(a.table.id) ?? -1;
  });
  const layers: Layer[] = ranked.map((c, k) => {
    const mine = layerOf.flatMap((l, i) => (l === k ? [i] : []));
    return {
      key: c.name,
      label: c.label || c.name,
      color: CONCEPT_TONES[k % CONCEPT_TONES.length],
      y: (ranked.length - k) * LAYER_GAP,
      atoms: mine.length,
      tables: new Set(mine.map((i) => atoms[i].table.id)).size,
    };
  });
  // Within a layer, the pieces of one tower lie side by side, not on one another.
  const slot = new Map<number, number>();
  const used = new Map<string, number>();
  atoms.forEach((a, i) => {
    const l = layerOf[i];
    if (l < 0) return;
    const key = `${l}:${a.table.id}`;
    const n = used.get(key) ?? 0;
    used.set(key, n + 1);
    slot.set(i, n);
  });

  // Inventory: a cell for each kind of piece.
  const kindOf = (a: Atom): ColumnRole | 'metric' =>
    a.metric ? 'metric' : (a.column?.role ?? 'other');
  const byKind = new Map<ColumnRole | 'metric', number[]>();
  atoms.forEach((a, i) => {
    const kind = kindOf(a);
    byKind.set(kind, [...(byKind.get(kind) ?? []), i]);
  });
  const cells: Cell[] = [];
  const inventory = new Map<number, Place>();
  const kinds = KINDS.filter((k) => byKind.get(k)?.length);
  const rows = Math.ceil(kinds.length / INVENTORY_COLUMNS);
  // A cell holds its biggest kind's pieces with room around them.
  const most = Math.max(...kinds.map((k) => byKind.get(k)!.length), 1);
  const INVENTORY_CELL = Math.min(Math.max(Math.sqrt(most) * 11 + 34, 70), 170);
  kinds.forEach((kind, n) => {
    const members = byKind.get(kind)!;
    const x = ((n % INVENTORY_COLUMNS) - (INVENTORY_COLUMNS - 1) / 2) * INVENTORY_CELL * 1.25;
    const z = (Math.floor(n / INVENTORY_COLUMNS) - (rows - 1) / 2) * INVENTORY_CELL * 1.35;
    cells.push({ kind, x, z, size: INVENTORY_CELL, count: members.length });
    const across = Math.ceil(Math.sqrt(members.length));
    const unit = Math.min((INVENTORY_CELL * 0.86) / across, 13);
    members.forEach((i, m) => {
      const size = unit * 0.78;
      inventory.set(i, {
        x: x - ((across - 1) * unit) / 2 + (m % across) * unit,
        y: kind === 'metric' ? size / 2 : 1.4,
        z: z - ((across - 1) * unit) / 2 + Math.floor(m / across) * unit,
        w: size,
        h: kind === 'metric' ? size : 2.8,
        d: size,
        color: ROLE[kind],
        alpha: 1,
      });
    });
  });

  const place = (mode: DioramaMode, i: number, layer?: string): Place => {
    const base = model[i];
    if (mode === 'model') return base;
    if (mode === 'relations') {
      const lit = keyed[i];
      return { ...base, color: lit ? TONE.link : base.color, alpha: lit ? 1 : 0.1 };
    }
    if (mode === 'concepts') {
      const l = layerOf[i];
      if (l < 0) return { ...base, alpha: layer ? 0 : 0.08 };
      const tower = towerOf.get(atoms[i].table.id)!;
      const n = slot.get(i) ?? 0;
      const across = Math.max(1, Math.ceil(Math.sqrt(used.get(`${l}:${tower.table.id}`) ?? 1)));
      const unit = tower.w / across;
      return {
        x: tower.x - tower.w / 2 + unit / 2 + (n % across) * unit,
        y: layers[l].y,
        z: tower.z - tower.w / 2 + unit / 2 + Math.floor(n / across) * unit,
        w: unit * 0.86,
        h: 2.4,
        d: unit * 0.86,
        color: layers[l].color,
        alpha: layer && layers[l].key !== layer ? 0 : 1,
      };
    }
    return inventory.get(i)!;
  };

  const far = Math.max(...model.map((p) => Math.hypot(p.x, p.z)), 1);
  const order = (i: number) => {
    // The outskirts set off first, with a little of each atom's own.
    const p = model[i];
    return 0.7 * (1 - Math.hypot(p.x, p.z) / far) + 0.3 * fract(Math.sin(i * 78.233) * 43758.5453);
  };
  const flight = (from: DioramaMode, to: DioramaMode): Flight => {
    if (from === 'inventory' || to === 'inventory')
      return { duration: 2000, stagger: 0.55, arc: 70, order };
    if (from === 'concepts' || to === 'concepts') {
      return {
        duration: 1300,
        stagger: 0.35,
        arc: 0,
        order: (i) => (layerOf[i] < 0 ? 0 : 1 - layerOf[i] / Math.max(layers.length, 1)),
      };
    }
    return { duration: 700, stagger: 0, arc: 0 };
  };

  const ground = Math.max(span.w, span.d) + 120;
  const view = (mode: DioramaMode, layer?: string) => {
    if (mode === 'concepts') {
      const selected = layers.find((l) => l.key === layer);
      if (selected) {
        return { target: new THREE.Vector3(0, selected.y, 0), size: ground * 1.05 };
      }
      return {
        target: new THREE.Vector3(0, ((layers.length + 1) * LAYER_GAP) / 2, 0),
        size: ground * 1.05 + layers.length * LAYER_GAP * 0.9,
      };
    }
    if (mode === 'inventory') {
      return {
        target: new THREE.Vector3(0, 0, 0),
        size: Math.max(INVENTORY_COLUMNS, rows * 1.3) * INVENTORY_CELL * 1.25,
      };
    }
    const top = Math.max(...towers.map((t) => t.top), 40);
    return {
      target: new THREE.Vector3(0, top * 0.42, 0),
      size: Math.max(ground * 0.95, top * 2.9),
    };
  };

  return { atoms, towers, arcs, layers, cells, checks, place, flight, view, layerOf, keyed };
}

function bounds(points: number[][]) {
  if (!points.length) return { cx: 0, cz: 0, w: 0, d: 0 };
  const xs = points.map((p) => p[0]);
  const zs = points.map((p) => p[1]);
  const [x0, x1, z0, z1] = [Math.min(...xs), Math.max(...xs), Math.min(...zs), Math.max(...zs)];
  return { cx: (x0 + x1) / 2, cz: (z0 + z1) / 2, w: x1 - x0, d: z1 - z0 };
}

const fract = (x: number) => x - Math.floor(x);
