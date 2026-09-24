import type { JoinKnowledge, TableKnowledge } from './knowledge';

export type Lane = 'event' | 'snapshot' | 'reference';

export const LANES: { lane: Lane; title: string; caption: string }[] = [
  { lane: 'event', title: '사건', caption: '결제·환불처럼 일어난 일, 한 행이 한 건' },
  { lane: 'snapshot', title: '일별 상태', caption: '유저·캐릭터의 하루치 상태' },
  { lane: 'reference', title: '기준정보', caption: '국가·서버·코드처럼 이름을 주는 표' },
];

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
