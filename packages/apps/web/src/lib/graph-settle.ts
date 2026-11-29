import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from 'd3-force';

// The force layout of the knowledge graph (concept-graph.ts lays it out around this),
// apart from anything else so a worker can run it with d3-force alone. Plain data in,
// plain positions out.

export type SettleNode = {
  id: string;
  kind: 'concept' | 'table' | 'term' | 'document';
  r: number;
  /** Where it starts. */
  x: number;
  y: number;
  /** Already placed on screen: it stays where it is and only the others move. */
  fixed?: boolean;
  /** How far another keeps from its centre, where it is wider than its kind's (a card). */
  collide?: number;
};

export type SettleLink = {
  source: string;
  target: string;
  kind: 'relation' | 'record' | 'mention' | 'term' | 'document' | 'broader';
  /** Its length at rest, where its ends are wider than its kind's. */
  distance?: number;
};

type Body = SettleNode & SimulationNodeDatum;

/**
 * The nodes run to rest, from where they start, a fixed number of steps: the same nodes
 * and links always come to the same places. Returns x, y for each node, in order.
 */
export function settle(nodes: SettleNode[], links: SettleLink[]): number[] {
  const bodies: Body[] = nodes.map((n) => (n.fixed ? { ...n, fx: n.x, fy: n.y } : { ...n }));
  const ties: (SimulationLinkDatum<Body> & Pick<SettleLink, 'kind' | 'distance'>)[] = links.map(
    (l) => ({
      ...l,
    }),
  );
  forceSimulation<Body>(bodies)
    .force(
      'link',
      forceLink<Body, (typeof ties)[number]>(ties)
        .id((n) => n.id)
        .distance((l) =>
          l.distance !== undefined
            ? l.distance
            : l.kind === 'relation'
              ? 150
              : l.kind === 'mention' || l.kind === 'broader'
                ? 110
                : l.kind === 'document'
                  ? 96
                  : 64,
        )
        .strength((l) =>
          l.kind === 'relation'
            ? 0.25
            : l.kind === 'mention' || l.kind === 'broader'
              ? 0.15
              : l.kind === 'document'
                ? 0.3
                : 0.9,
        ),
    )
    .force(
      'charge',
      forceManyBody<Body>()
        .strength((n) => (n.kind === 'concept' ? -700 : -120))
        .distanceMax(520),
    )
    .force(
      'collide',
      forceCollide<Body>((n) => n.collide ?? (n.kind === 'concept' ? n.r + 34 : 30)),
    )
    .force('x', forceX<Body>(0).strength(0.07))
    .force('y', forceY<Body>(0).strength(0.12))
    .stop()
    .tick(420);
  return bodies.flatMap((b) => [b.x!, b.y!]);
}
