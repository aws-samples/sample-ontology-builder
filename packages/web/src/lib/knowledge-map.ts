import i18n from '../i18n';
import type { ColumnKnowledge, ColumnRole, JoinKnowledge, TableKnowledge } from './knowledge';

export type Lane = 'event' | 'snapshot' | 'reference';

/** The map's lanes; a title and caption are in the screen's language when read. */
export const LANES: { lane: Lane; readonly title: string; readonly caption: string }[] = (
  ['event', 'snapshot', 'reference'] as const
).map((lane) => ({
  lane,
  get title() {
    return i18n.t(`concepts:lanes.${lane}.title`);
  },
  get caption() {
    return i18n.t(`concepts:lanes.${lane}.caption`);
  },
}));

export const NODE_WIDTH = 236;
export const NODE_HEIGHT = 58;
const LANE_GAP = 150;
const ROW_GAP = 14;
export const HEADER_HEIGHT = 58;

export function laneOf(table: TableKnowledge): Lane {
  if (table.role === 'event') return 'event';
  if (table.role === 'dimension' || table.role === 'dictionary') return 'reference';
  return 'snapshot';
}

export type PlacedTable = { table: TableKnowledge; lane: Lane; x: number; y: number };

export type MapLayout = {
  nodes: PlacedTable[];
  width: number;
  height: number;
  lanes: { lane: Lane; x: number; count: number }[];
};

/**
 * Deterministic lanes: the same knowledge always draws the same picture. Within a lane
 * tables are ordered by where their neighbours sit, a few passes, so lines cross less.
 */
export function layoutMap(tables: TableKnowledge[], joins: JoinKnowledge[]): MapLayout {
  const byLane = new Map<Lane, TableKnowledge[]>(LANES.map(({ lane }) => [lane, []]));
  for (const table of [...tables].sort((a, b) => a.id.localeCompare(b.id))) {
    byLane.get(laneOf(table))!.push(table);
  }
  const neighbours = new Map<string, string[]>(tables.map((t) => [t.id, []]));
  for (const join of joins) {
    neighbours.get(join.child_table)?.push(join.parent_table);
    neighbours.get(join.parent_table)?.push(join.child_table);
  }
  const rank = new Map<string, number>();
  const assign = () =>
    byLane.forEach((list) => list.forEach((table, index) => rank.set(table.id, index)));
  assign();
  for (let pass = 0; pass < 4; pass++) {
    byLane.forEach((list, lane) => {
      const centre = (table: TableKnowledge) => {
        const others = (neighbours.get(table.id) ?? []).filter(
          (id) => rank.has(id) && laneOf(tables.find((t) => t.id === id)!) !== lane,
        );
        if (!others.length) return rank.get(table.id)!;
        return others.reduce((sum, id) => sum + rank.get(id)!, 0) / others.length;
      };
      const order = new Map(list.map((t) => [t.id, centre(t)]));
      list.sort((a, b) => order.get(a.id)! - order.get(b.id)! || a.id.localeCompare(b.id));
    });
    assign();
  }
  const tallest = Math.max(1, ...[...byLane.values()].map((list) => list.length));
  const height = HEADER_HEIGHT + tallest * (NODE_HEIGHT + ROW_GAP);
  const nodes: PlacedTable[] = [];
  const lanes = LANES.map(({ lane }, column) => {
    const list = byLane.get(lane)!;
    const x = column * (NODE_WIDTH + LANE_GAP);
    // A shorter lane sits in the middle of the tallest one.
    const top = HEADER_HEIGHT + ((tallest - list.length) * (NODE_HEIGHT + ROW_GAP)) / 2;
    list.forEach((table, index) =>
      nodes.push({ table, lane, x, y: top + index * (NODE_HEIGHT + ROW_GAP) }),
    );
    return { lane, x, count: list.length };
  });
  return { nodes, width: LANES.length * NODE_WIDTH + (LANES.length - 1) * LANE_GAP, height, lanes };
}

/** A join as a curve from the child's side to the parent's side. */
export function joinPath(child: PlacedTable, parent: PlacedTable): string {
  const cy = child.y + NODE_HEIGHT / 2;
  const py = parent.y + NODE_HEIGHT / 2;
  if (child.lane === parent.lane) {
    // Same lane: an arc out on the right, back in.
    const x = child.x + NODE_WIDTH;
    const reach = 46 + Math.abs(py - cy) * 0.18;
    return `M ${x} ${cy} C ${x + reach} ${cy}, ${x + reach} ${py}, ${x} ${py}`;
  }
  const forward = parent.x > child.x;
  const sx = forward ? child.x + NODE_WIDTH : child.x;
  const ex = forward ? parent.x : parent.x + NODE_WIDTH;
  const bend = Math.max(60, Math.abs(ex - sx) * 0.45);
  const dir = forward ? 1 : -1;
  return `M ${sx} ${cy} C ${sx + bend * dir} ${cy}, ${ex - bend * dir} ${py}, ${ex} ${py}`;
}

// The drilled-in picture: one table with every column, its neighbours beside it with the
// columns they join on, and a line per column pair.
export const FOCUS_HEAD = 56;
export const FOCUS_ROW = 26;
export const FOCUS_WIDTH = 310;
export const SIDE_WIDTH = 280;
const SIDE_GAP = 150;
const CARD_GAP = 16;
const CARD_FOOT = 10;

const ROLE_ORDER: ColumnRole[] = [
  'time',
  'identifier',
  'code',
  'dimension',
  'measure',
  'attribute',
  'other',
];

/** Columns in reading order: time, identifiers and codes first, as the inspector lists them. */
export function orderedColumns(table: TableKnowledge): ColumnKnowledge[] {
  return ROLE_ORDER.flatMap((role) => table.columns.filter((c) => c.role === role));
}

export type FocusRow = {
  key: string;
  column: string;
  /** The code group a join is limited to, shown beside the column it joins on. */
  scope: [string, string][];
  y: number;
};

export type FocusCard = {
  table: TableKnowledge;
  side: 'left' | 'centre' | 'right';
  x: number;
  y: number;
  width: number;
  height: number;
  rows: FocusRow[];
};

export type FocusLink = {
  join: JoinKnowledge;
  focusColumn: string;
  other: string;
  otherRow: string;
  /** From the child's column to the parent's, so an arrow ends on the parent. */
  path: string;
};

export type FocusLayout = {
  centre: FocusCard;
  cards: FocusCard[];
  links: FocusLink[];
  width: number;
  height: number;
};

const cardHeight = (rows: number) => FOCUS_HEAD + rows * FOCUS_ROW + CARD_FOOT;
const rowCentre = (index: number) => FOCUS_HEAD + index * FOCUS_ROW + FOCUS_ROW / 2;
const mean = (values: number[]) => values.reduce((sum, v) => sum + v, 0) / (values.length || 1);

/**
 * Tables that point at this one sit on the left, tables it points at on the right. Each
 * neighbour sits level with the columns it joins, pushed down only as far as it must be.
 */
export function layoutFocus(
  table: TableKnowledge,
  tables: TableKnowledge[],
  joins: JoinKnowledge[],
): FocusLayout {
  const byId = new Map(tables.map((t) => [t.id, t]));
  const columns = orderedColumns(table);
  const centreX = SIDE_WIDTH + SIDE_GAP;
  const rowY = new Map(columns.map((c, i) => [c.name, rowCentre(i)]));
  const centre: FocusCard = {
    table,
    side: 'centre',
    x: centreX,
    y: 0,
    width: FOCUS_WIDTH,
    height: cardHeight(columns.length),
    rows: columns.map((c) => ({ key: c.name, column: c.name, scope: [], y: rowY.get(c.name)! })),
  };

  type Draft = {
    table: TableKnowledge;
    side: 'left' | 'right';
    rows: Map<string, { column: string; scope: [string, string][]; anchor: number }>;
    links: { join: JoinKnowledge; focusColumn: string; row: string }[];
  };
  const drafts = new Map<string, Draft>();
  for (const join of joins) {
    const outgoing = join.child_table === table.id;
    const incoming = join.parent_table === table.id;
    if (outgoing === incoming) continue;
    const other = byId.get(outgoing ? join.parent_table : join.child_table);
    if (!other) continue;
    let draft = drafts.get(other.id);
    if (!draft) {
      draft = { table: other, side: outgoing ? 'right' : 'left', rows: new Map(), links: [] };
      drafts.set(other.id, draft);
    }
    for (const [child, parent] of join.pairs) {
      const focusColumn = outgoing ? child : parent;
      const anchor = rowY.get(focusColumn);
      if (anchor === undefined) continue;
      const column = outgoing ? parent : child;
      const scope = join.parent_conditions;
      const key = [column, ...scope.map(([k, v]) => `${k}=${v}`)].join('|');
      const row = draft.rows.get(key);
      draft.rows.set(key, { column, scope, anchor: Math.min(anchor, row?.anchor ?? anchor) });
      draft.links.push({ join, focusColumn, row: key });
    }
  }

  const cards: FocusCard[] = [];
  for (const side of ['left', 'right'] as const) {
    const list = [...drafts.values()]
      .filter((d) => d.side === side && d.rows.size)
      .map((d) => ({ d, anchor: mean([...d.rows.values()].map((r) => r.anchor)) }))
      .sort((a, b) => a.anchor - b.anchor || a.d.table.id.localeCompare(b.d.table.id));
    let next = 0;
    for (const { d, anchor } of list) {
      const rows = [...d.rows.entries()].sort(([, a], [, b]) => a.anchor - b.anchor);
      const height = cardHeight(rows.length);
      const y = Math.max(next, anchor - FOCUS_HEAD - (rows.length * FOCUS_ROW) / 2);
      next = y + height + CARD_GAP;
      cards.push({
        table: d.table,
        side,
        x: side === 'left' ? 0 : centreX + FOCUS_WIDTH + SIDE_GAP,
        y,
        width: SIDE_WIDTH,
        height,
        rows: rows.map(([key, r], i) => ({
          key,
          column: r.column,
          scope: r.scope,
          y: y + rowCentre(i),
        })),
      });
    }
  }

  const links: FocusLink[] = [];
  for (const card of cards) {
    const draft = drafts.get(card.table.id)!;
    for (const { join, focusColumn, row } of draft.links) {
      const other = card.rows.find((r) => r.key === row)!;
      const left = card.side === 'left';
      const mine = { x: left ? centreX : centreX + FOCUS_WIDTH, y: rowY.get(focusColumn)! };
      const theirs = { x: left ? card.x + card.width : card.x, y: other.y };
      const [from, to] = join.child_table === table.id ? [mine, theirs] : [theirs, mine];
      const bend = Math.abs(to.x - from.x) * 0.45 * (to.x > from.x ? 1 : -1);
      links.push({
        join,
        focusColumn,
        other: card.table.id,
        otherRow: row,
        path: `M ${from.x} ${from.y} C ${from.x + bend} ${from.y}, ${to.x - bend} ${to.y}, ${to.x} ${to.y}`,
      });
    }
  }

  return {
    centre,
    cards,
    links,
    width: 2 * SIDE_WIDTH + 2 * SIDE_GAP + FOCUS_WIDTH,
    height: Math.max(centre.height, ...cards.map((c) => c.y + c.height)),
  };
}
