import * as THREE from 'three';
import { scenePalette } from '../../components/diorama/scene-palette';
import { locale } from '../../i18n';
import { returnedRole } from '../../lib/answer-values';
import { SHORT, toNumber } from '../../lib/format';
import { internalColumn } from '../../lib/identifier-reference';
import type { Flight, Place } from '../../components/diorama/atoms';
import type { AnswerRead } from '../../lib/answer-basis';
import type { ColumnRole, KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';

/**
 * One answer as a model of how it was made, in four steps over the same pieces:
 * - read: the tables it read, as towers of their columns, the columns it used lit;
 * - join: the joins it made, arched from key to key, all but the keys turned to glass;
 * - filter: its rows (drawn, not counted) flowing out of the table they are counted from
 *   through each condition, period and rule it applied, some left on the floor at each;
 * - group: what passed gathered into the answer's rows, each a bar as high as its value.
 * Only the bars are the answer's numbers; the rows and how many each sieve keeps are a
 * picture, said so on the screen.
 */

export type AnswerStep = 'read' | 'join' | 'filter' | 'group';
export const STEPS: AnswerStep[] = ['read', 'join', 'filter', 'group'];

export type Sieve = {
  key: string;
  kind: 'condition' | 'period' | 'rule';
  label: string;
  x: number;
};
export type Axis = { key: string; label: string; x: number; z: number };
export type Bar = {
  key: string;
  label: string;
  value: number | null;
  text: string;
  x: number;
  z: number;
  h: number;
};
export type Tower = { id: string; label: string; x: number; z: number; w: number; top: number };

const SLAB = 4.6;
const STEP = 5.7;
const ROWS = 180;
const SIEVE_GAP = 110;
const BAR_W = 16;
const BAR_MAX = 120;
const MAX_BARS = 24;

// The theme's scene colours (components/diorama/scene-palette.ts), read when a scene is built.
const TONE = {
  get used() {
    return scenePalette().lit;
  },
  get idle() {
    return scenePalette().idle;
  },
  get row() {
    return scenePalette().row;
  },
  get left() {
    return scenePalette().warning;
  },
  get bar() {
    return scenePalette().lit;
  },
};
// The kinds of column drawn in their own colour; the rest are the used one.
const ROLE_LIT: ColumnRole[] = ['identifier', 'time', 'measure', 'code'];
const ROLE = (role: ColumnRole) =>
  ROLE_LIT.includes(role) ? scenePalette().kind[role] : undefined;

export type AnswerModel = {
  towers: Tower[];
  joins: { from: number; to: number }[];
  sieves: Sieve[];
  bars: Bar[];
  axes: Axis[];
  more: number;
  count: number;
  place: (step: AnswerStep, i: number) => Place;
  flight: (from: AnswerStep, to: AnswerStep) => Flight;
  view: (step: AnswerStep) => { target: THREE.Vector3; size: number };
  /** What a step shows, to be framed whole: its pieces, and its arcs or sieves. */
  bounds: (step: AnswerStep) => THREE.Box3;
  /** Atoms that are columns a join pairs (lit in the join step). */
  keyed: boolean[];
};

const column = (ref: string) => internalColumn(ref)?.column ?? ref.split('.').slice(2).join('.');
const tableOf = (ref: string) => internalColumn(ref)?.table ?? ref.split('.').slice(0, 2).join('.');

export function answerModel(
  answer: Answer,
  read: AnswerRead,
  snapshot: KnowledgeSnapshot | undefined,
  words: { period: (start?: string | null, end?: string | null) => string; hidden: string },
): AnswerModel {
  // What it used of each table: the columns its joins, conditions, periods and rules name,
  // and those its figures and breakdowns read.
  const used = new Map<string, Set<string>>();
  const mark = (table: string, name: string) => {
    if (!name) return;
    if (!used.has(table)) used.set(table, new Set());
    used.get(table)!.add(name);
  };
  for (const j of read.joins) {
    mark(tableOf(j.child), column(j.child));
    mark(tableOf(j.parent), column(j.parent));
  }
  for (const f of read.filters) mark(f.table, f.column);
  for (const p of read.periods) mark(p.table, p.key);
  for (const r of read.rules ?? []) mark(r.table, r.column);
  for (const m of answer.spec?.measures ?? []) {
    const metric = m.metric ? snapshot?.metrics.find((x) => x.id === m.metric) : undefined;
    if (metric?.target_column) mark(metric.table, metric.target_column);
    if (m.table && m.column) mark(m.table, m.column);
  }
  for (const d of answer.spec?.dimensions ?? []) if (d.table && d.column) mark(d.table, d.column);

  // Read: the towers in a row, the one the rows are counted from first.
  const counted =
    read.ratios?.[0]?.numerator.rows_from?.id ?? read.periods[0]?.table ?? read.tables[0]?.id;
  const order = [...read.tables].sort(
    (a, b) => Number(b.id === counted) - Number(a.id === counted),
  );
  const pieces: { tower: number; role: ColumnRole; name: string; lit: boolean }[] = [];
  const towers: Tower[] = order.map((t, n) => {
    const known = snapshot?.tables.find((k) => k.id === t.id);
    const columns = known?.columns.map((c) => ({ name: c.name, role: c.role })) ?? [];
    const mine = used.get(t.id) ?? new Set<string>();
    // A table the knowledge no longer holds: the columns the answer named of it.
    const shown = columns.length
      ? columns
      : [...mine].map((name) => ({ name, role: 'other' as ColumnRole }));
    const step = Math.min(STEP, 120 / Math.max(shown.length, 1));
    shown.forEach((c) =>
      pieces.push({ tower: n, role: c.role, name: c.name, lit: mine.has(c.name) }),
    );
    const w = 14 + 12 * Math.min(Math.log10((known?.rows ?? 0) + 1) / 9, 1);
    return {
      id: t.id,
      label: t.label || t.id,
      x: n * 60,
      z: (n % 2) * 26,
      w,
      top: shown.length * step,
    };
  });
  const shift = ((towers.length - 1) * 60) / 2;
  for (const t of towers) t.x -= shift + 170;
  const slabs = pieces.map((p, i) => {
    const t = towers[p.tower];
    const before = pieces.slice(0, i).filter((q) => q.tower === p.tower).length;
    const count = pieces.filter((q) => q.tower === p.tower).length;
    const step = Math.min(STEP, 120 / Math.max(count, 1));
    return {
      x: t.x,
      y: (step * SLAB) / STEP / 2 + before * step,
      z: t.z,
      w: t.w,
      h: (step * SLAB) / STEP,
      d: t.w,
      color: p.lit ? (ROLE(p.role) ?? TONE.used) : TONE.idle,
      alpha: p.lit ? 1 : 0.55,
    } satisfies Place;
  });
  const index = new Map(pieces.map((p, i) => [`${towers[p.tower].id}.${p.name}`, i]));
  const keyed = pieces.map(() => false);
  const joins = read.joins.flatMap((j) => {
    const from = index.get(`${tableOf(j.child)}.${column(j.child)}`);
    const to = index.get(`${tableOf(j.parent)}.${column(j.parent)}`);
    if (from === undefined || to === undefined) return [];
    keyed[from] = keyed[to] = true;
    return [{ from, to }];
  });

  // Filter: a sieve for each thing that kept rows out.
  const sieves: Sieve[] = [
    ...read.filters.map((f) => ({
      kind: 'condition' as const,
      label: `${f.column_label || f.column} ${f.op} ${f.values.join(', ')}`,
    })),
    ...read.periods
      .filter((p) => p.start || p.end)
      .map((p) => ({ kind: 'period' as const, label: words.period(p.start, p.end) })),
    ...(read.rules ?? []).map((r) => ({
      kind: 'rule' as const,
      label: r.how === 'hidden' ? words.hidden : `${r.column_label || r.column} = ${r.value}`,
    })),
  ].map((s, n) => ({ ...s, key: `sieve:${n}`, x: -60 + n * SIEVE_GAP }));
  const end = sieves.length ? sieves[sieves.length - 1].x + 50 : -10;
  // Which sieve each drawn row stops at (sieves.length: none, it passes).
  const fate = Array.from({ length: ROWS }, (_, k) => {
    for (let s = 0; s < sieves.length; s++) if (hash(k * 31 + s) < 0.2) return s;
    return sieves.length;
  });

  // Group: the answer's rows, each a bar its value high, on a floor laid out by what it
  // was broken down by: the first breakdown along one side, the second along the other.
  const shownRows = answer.rows.slice(0, MAX_BARS);
  const valueAt = numericColumn(answer);
  const keysAt = answer.columns
    .map((_, c) => c)
    .filter((c) => c !== valueAt)
    .slice(0, 2);
  const values = shownRows.map((r) => (valueAt < 0 ? null : toNumber(r[valueAt])));
  const top = Math.max(...values.map((v) => Math.abs(v ?? 0)), 1);
  const distinct = keysAt.map((c) => [...new Set(shownRows.map((r) => r[c] ?? ''))]);
  const along = distinct[0] ?? [''];
  const across = distinct[1] ?? [''];
  const gap = BAR_W + 12;
  const x0 = end + 90;
  const bars: Bar[] = shownRows.map((r, n) => {
    const v = values[n];
    const i = keysAt[0] === undefined ? n : along.indexOf(r[keysAt[0]] ?? '');
    const j = keysAt[1] === undefined ? 0 : across.indexOf(r[keysAt[1]] ?? '');
    return {
      key: `bar:${n}`,
      label: keysAt.map((c) => r[c]).join(' · ') || answer.columns[valueAt] || '',
      value: v,
      text: valueAt < 0 ? '' : compact(r[valueAt]),
      x: x0 + i * gap,
      z: j * gap,
      h: v === null ? 1 : Math.max((Math.abs(v) / top) * BAR_MAX, 2),
    };
  });
  // The floor's two sides, named by the breakdowns' values.
  const axes: Axis[] = [
    ...(keysAt[0] === undefined
      ? []
      : along.map((v, i) => ({
          key: `axis:x:${i}`,
          label: v ?? '',
          x: x0 + i * gap,
          z: across.length * gap,
        }))),
    ...(keysAt[1] === undefined
      ? []
      : across.map((v, j) => ({
          key: `axis:z:${j}`,
          label: v ?? '',
          x: x0 + along.length * gap,
          z: j * gap,
        }))),
  ];
  const passed = fate.flatMap((f, k) => (f === sieves.length ? [k] : []));
  const barOf = new Map<number, number>();
  passed.forEach((k, n) => barOf.set(k, bars.length ? n % bars.length : -1));

  const count = slabs.length + ROWS + bars.length;
  const isRow = (i: number) => i >= slabs.length && i < slabs.length + ROWS;
  const base = towers[0];

  const rowAt = (k: number, step: AnswerStep): Place => {
    const size = 3.2;
    const hidden = {
      x: base?.x ?? 0,
      y: 6,
      z: base?.z ?? 0,
      w: 0.1,
      h: 0.1,
      d: 0.1,
      color: TONE.row,
      alpha: 0,
    };
    if (step === 'read' || step === 'join' || !base) return hidden;
    const f = fate[k];
    const jitter = (s: number) => hash(k * 7 + s) - 0.5;
    if (step === 'filter') {
      if (f < sieves.length) {
        // Left on the floor before the sieve that kept it out.
        const x = sieves[f].x - 12 - hash(k) * 26;
        return {
          x,
          y: size / 2,
          z: jitter(1) * 60,
          w: size,
          h: size,
          d: size,
          color: TONE.left,
          alpha: 0.55,
        };
      }
      const n = passed.indexOf(k);
      return {
        x: end + 10 + (n % 6) * 5,
        y: size / 2 + Math.floor(n / 36) * 4,
        z: (Math.floor(n / 6) % 6) * 5 - 15,
        w: size,
        h: size,
        d: size,
        color: TONE.row,
        alpha: 1,
      };
    }
    // Group: what passed goes into its bar and is gone in it; what was left stays faint.
    if (f < sieves.length) {
      return { ...rowAt(k, 'filter'), alpha: 0.18 };
    }
    const b = bars[barOf.get(k) ?? -1];
    if (!b) return { ...hidden, x: end, alpha: 0 };
    return { x: b.x, y: b.h / 2, z: b.z, w: 0.1, h: 0.1, d: 0.1, color: TONE.bar, alpha: 0 };
  };

  const place = (step: AnswerStep, i: number): Place => {
    if (i < slabs.length) {
      const s = slabs[i];
      if (step === 'join')
        return keyed[i] ? { ...s, color: TONE.used, alpha: 1 } : { ...s, alpha: 0.1 };
      if (step === 'filter' || step === 'group') return { ...s, alpha: s.alpha * 0.35 };
      return s;
    }
    if (isRow(i)) return rowAt(i - slabs.length, step);
    const b = bars[i - slabs.length - ROWS];
    if (step !== 'group')
      return { x: b.x, y: 0.05, z: b.z, w: BAR_W, h: 0.1, d: BAR_W, color: TONE.bar, alpha: 0 };
    return { x: b.x, y: b.h / 2, z: b.z, w: BAR_W, h: b.h, d: BAR_W, color: TONE.bar, alpha: 1 };
  };

  const flight = (from: AnswerStep, to: AnswerStep): Flight => {
    const rows = (i: number) => (isRow(i) ? 0.15 + 0.85 * ((i - slabs.length) / ROWS) : 0);
    if (to === 'filter' && from !== 'group')
      return { duration: 2200, stagger: 0.6, arc: 30, order: rows };
    if (to === 'group') return { duration: 1800, stagger: 0.5, arc: 50, order: rows };
    return { duration: 900, stagger: 0, arc: 0 };
  };

  const view = (step: AnswerStep) => {
    if (step === 'read' || step === 'join') {
      const x = towers.length ? (towers[0].x + towers[towers.length - 1].x) / 2 : 0;
      return { target: new THREE.Vector3(x, 24, 0), size: Math.max(towers.length * 70, 170) };
    }
    if (step === 'filter') {
      const x0 = base?.x ?? -100;
      return {
        target: new THREE.Vector3((x0 + end) / 2 + 20, 16, 0),
        size: Math.max(end - x0 + 40, 220),
      };
    }
    const x0 = bars[0]?.x ?? end;
    const x1 = bars.length ? Math.max(...bars.map((b) => b.x)) : end;
    return {
      target: new THREE.Vector3((x0 + x1) / 2, BAR_MAX / 3, 0),
      size: Math.max(x1 - x0 + 200, 320),
    };
  };

  const bounds = (step: AnswerStep) => {
    const box = new THREE.Box3();
    const half = new THREE.Vector3();
    for (let i = 0; i < count; i++) {
      const p = place(step, i);
      if (p.alpha < 0.03 || p.w < 0.5) continue;
      half.set(p.w / 2, p.h / 2, p.d / 2);
      box.expandByPoint(new THREE.Vector3(p.x, p.y, p.z).sub(half));
      box.expandByPoint(new THREE.Vector3(p.x, p.y, p.z).add(half));
    }
    if (step === 'join') {
      for (const { from, to } of joins) {
        const a = place('join', from);
        const b = place('join', to);
        const reach = Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z);
        box.expandByPoint(
          new THREE.Vector3(
            (a.x + b.x) / 2,
            Math.max(a.y, b.y) + 20 + reach * 0.35,
            (a.z + b.z) / 2,
          ),
        );
      }
    }
    if (step === 'filter') {
      for (const sieve of sieves) {
        box.expandByPoint(new THREE.Vector3(sieve.x, 0, -45));
        box.expandByPoint(new THREE.Vector3(sieve.x, 64, 45));
      }
    }
    return box;
  };

  return {
    towers,
    joins,
    sieves,
    bars,
    axes,
    more: Math.max(answer.rows.length - MAX_BARS, 0),
    count,
    place,
    flight,
    view,
    bounds,
    keyed: [...keyed, ...Array(ROWS + bars.length).fill(false)],
  };
}

/** The answer's column its bars stand for: the last one whose values are numbers. */
function numericColumn(answer: Answer): number {
  for (let c = answer.columns.length - 1; c >= 0; c--) {
    const role = returnedRole(answer, c);
    if (role && role !== 'unknown' && role !== 'measure') continue;
    const values = answer.rows.map((r) => r[c]).filter((v) => v !== null && v !== '');
    if (values.length && values.every((v) => toNumber(v) !== null)) return c;
  }
  return -1;
}

const hash = (n: number) => {
  const x = Math.sin(n * 12.9898 + 78.233) * 43758.5453;
  return x - Math.floor(x);
};

/** A value as a reader takes it in at a glance: 182000000 as 1.8억 (182M); a zero, or a
 * value below zero that rounds to one, as 0, never -0. */
function compact(v: string | null | undefined): string {
  const n = toNumber(v);
  if (n === null) return v ?? '-';
  return new Intl.NumberFormat(locale(), {
    ...SHORT,
    maximumFractionDigits: 1,
    signDisplay: 'negative',
  }).format(n);
}
