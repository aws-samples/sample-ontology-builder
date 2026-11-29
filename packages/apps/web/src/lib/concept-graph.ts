import { settle, type SettleLink } from './graph-settle';
import { internalColumn } from './identifier-reference';
import type {
  ConceptBinding,
  RelationType,
  ConceptKnowledge,
  ConceptRelation,
  KnowledgeSnapshot,
  MetricKnowledge,
  TableKnowledge,
  TermKnowledge,
} from './knowledge';
import { FOCUS_HEAD, FOCUS_ROW, SIDE_WIDTH, type FocusCard } from './knowledge-map';
import type { ProjectGraphNode } from './project-graph';

// The knowledge as people think of it: business concepts (유저, 결제, 상품 …) joined by
// the relations the analysis derived (a character's user, a user's first country), with
// the tables that record them hanging off each. Documents and APIs will hang off the
// same concepts: one instance has one IRI wherever it appears.

export type Identifier = { table: string; column: string };

export function parseIdentifier(ref: string): Identifier {
  const internal = internalColumn(ref);
  if (internal) return internal;
  const cut = ref.lastIndexOf('.');
  return { table: ref.slice(0, cut), column: ref.slice(cut + 1) };
}

export type ConceptInfo = {
  /** A source projection is read-only and never inserted into the SQL snapshot. */
  projectNode?: ProjectGraphNode;
  concept: ConceptKnowledge;
  /** Where it appears, in the tables of the scope. */
  bindings: ConceptBinding[];
  /** Every column of those bindings. */
  identifiers: Identifier[];
  tables: string[];
  /** Tables whose rows are this concept's instances. */
  records: string[];
  metrics: MetricKnowledge[];
  terms: TermKnowledge[];
  /** No relation in or out: nothing measured or stated connects it to another concept. */
  isolated: boolean;
  /** Documents that speak of it. */
  documents: string[];
};

/** A document, by the concepts its analysis read in it. */
export type DocumentSource = {
  id: string;
  name: string;
  summary: string;
  concepts: string[];
  /** Explicitly documented storage, independent of a business-concept identity. */
  tables?: string[];
};

/** Each `from` has a `to`, through one or more relations (first and last country …). */
export type ConceptLink = {
  from: string;
  to: string;
  tables: string[];
  relations: ConceptRelation[];
  /** At least one of them rests on a measured join. */
  measured: boolean;
  /** Kinds of relation documents state between them (운영한다, 출시된다). */
  stated: RelationType[];
};

export type ConceptGraph = {
  standaloneTables?: string[];
  concepts: ConceptInfo[];
  links: ConceptLink[];
  /** A concept that is a kind of a broader one (narrower → broader), both shown. */
  kinds?: { from: string; to: string }[];
  /** The concept a table's rows are instances of. */
  home: Map<string, string>;
};

export function conceptGraph(
  snapshot: KnowledgeSnapshot,
  tables: TableKnowledge[],
  documents: DocumentSource[] = [],
): ConceptGraph {
  const scope = new Set(tables.map((t) => t.id));
  const withoutDatabase = snapshot.tables.length === 0 && tables.length === 0;
  const links = new Map<string, ConceptLink>();
  const link = (from: string, to: string) => {
    const key = `${from}>${to}`;
    const found = links.get(key) ?? {
      from,
      to,
      tables: [],
      relations: [],
      measured: false,
      stated: [],
    };
    links.set(key, found);
    return found;
  };
  for (const relation of snapshot.concept_relations ?? []) {
    if (!scope.has(relation.table)) continue;
    const found = link(relation.subject, relation.object);
    if (!found.tables.includes(relation.table)) found.tables.push(relation.table);
    found.relations.push(relation);
    found.measured ||= relation.join !== null;
  }
  for (const kind of snapshot.relation_types ?? []) link(kind.domain, kind.range).stated.push(kind);
  const kinds = (snapshot.concepts ?? []).flatMap((c) =>
    (c.broader ?? []).map((broader) => ({ from: c.name, to: broader })),
  );
  const linked = new Set([
    ...[...links.values()].flatMap((l) => [l.from, l.to]),
    ...kinds.flatMap((k) => [k.from, k.to]),
  ]);

  const home = new Map<string, string>();
  const concepts = (snapshot.concepts ?? []).map((concept): ConceptInfo => {
    const bindings = (concept.bindings ?? []).filter((b) => scope.has(b.table));
    const records = [
      ...new Set(bindings.filter((b) => b.identity && b.aligned).map((b) => b.table)),
    ];
    for (const table of records) home.set(table, concept.name);
    return {
      concept,
      bindings,
      identifiers: bindings.flatMap((b) => b.columns.map((column) => ({ table: b.table, column }))),
      tables: [...new Set(bindings.map((b) => b.table))],
      records,
      metrics: [],
      terms: [],
      isolated: !linked.has(concept.name),
      documents: documents.filter((d) => d.concepts.includes(concept.name)).map((d) => d.id),
    };
  });
  const byName = new Map(concepts.map((c) => [c.concept.name, c]));
  // A column that alone names an instance: "유저 수" counts users wherever it is computed.
  const identified = new Map<string, string>();
  for (const c of concepts) {
    for (const b of c.bindings) {
      const key = `${b.table}.${b.columns[0]}`;
      if (b.aligned && b.columns.length === 1 && !identified.has(key)) {
        identified.set(key, c.concept.name);
      }
    }
  }

  for (const metric of snapshot.metrics) {
    if (!scope.has(metric.table)) continue;
    const counted =
      metric.aggregation === 'count_distinct' && metric.target_column
        ? identified.get(`${metric.table}.${metric.target_column}`)
        : undefined;
    byName.get(counted ?? home.get(metric.table) ?? '')?.metrics.push(metric);
  }
  for (const term of snapshot.terms ?? []) {
    const names = new Set(
      term.refers.flatMap((ref) => {
        if (!ref.table || !scope.has(ref.table)) return [];
        const named = ref.column ? identified.get(`${ref.table}.${ref.column}`) : undefined;
        const name = named ?? home.get(ref.table);
        return name ? [name] : [];
      }),
    );
    for (const name of names) byName.get(name)?.terms.push(term);
  }

  // A concept documents brought in has no tables; it is there as long as they speak of it.
  const held = concepts.filter(
    (c) =>
      withoutDatabase ||
      c.tables.length ||
      c.documents.length ||
      c.concept.source?.startsWith('document:') ||
      c.concept.source?.startsWith('collection:'),
  );
  // A broader concept holds no table of its own (단말 over the device records): it is
  // there while a concept shown is a kind of it.
  const over = new Set(
    kinds.filter((k) => held.some((c) => c.concept.name === k.from)).map((k) => k.to),
  );
  const shown = concepts.filter((c) => held.includes(c) || over.has(c.concept.name));
  const names = new Set(shown.map((c) => c.concept.name));
  return {
    concepts: shown,
    links: [...links.values()].filter((l) => names.has(l.from) && names.has(l.to)),
    kinds: kinds.filter((k) => names.has(k.from) && names.has(k.to)),
    home,
  };
}

export type GraphNode = {
  id: string;
  kind: 'concept' | 'table' | 'term' | 'document';
  /** Concept name, table id, the term, or a document id. */
  ref: string;
  r: number;
  x: number;
  y: number;
  /** Kept where it is drawn while a grown layout settles (use-graph-layout.ts). */
  fixed?: boolean;
};

export type GraphEdge = {
  id: string;
  kind: 'relation' | 'record' | 'mention' | 'term' | 'document' | 'broader';
  source: GraphNode;
  target: GraphNode;
  link?: ConceptLink;
};

export type GraphLayout = {
  nodes: GraphNode[];
  edges: GraphEdge[];
  bounds: { x: number; y: number; width: number; height: number };
};

type Link = SettleLink & { link?: ConceptLink };

/** The graph's nodes where they start, and its links, before the layout has run. */
export type PreparedLayout = { nodes: GraphNode[]; links: Link[] };

export const conceptRadius = (info: ConceptInfo) => 14 + 5 * Math.sqrt(info.tables.length);

/**
 * A force layout, run to rest before drawing (on the page's thread; use-graph-layout.ts
 * runs it in a worker). The nodes go in a fixed order from fixed starting places, so the
 * same knowledge always draws the same picture.
 */
export function layoutGraph(
  graph: ConceptGraph,
  tables: TableKnowledge[],
  documents: DocumentSource[] = [],
): GraphLayout {
  const prepared = prepareLayout(graph, tables, documents);
  return assembleLayout(prepared, settle(prepared.nodes, prepared.links));
}

/** The nodes, in their fixed order and starting places, and the links between them. */
export function prepareLayout(
  graph: ConceptGraph,
  tables: TableKnowledge[],
  documents: DocumentSource[] = [],
): PreparedLayout {
  const nodes: GraphNode[] = [];
  const at = new Map<string, GraphNode>();
  const add = (node: Omit<GraphNode, 'x' | 'y'>) => {
    const index = nodes.length;
    // Start on a spiral, as d3 would, but from our own order.
    const angle = index * 2.399963;
    const radius = 12 * Math.sqrt(index + 0.5);
    const placed = { ...node, x: radius * Math.cos(angle), y: radius * Math.sin(angle) };
    nodes.push(placed);
    at.set(node.id, placed);
  };
  const ordered = [...graph.concepts].sort(
    (a, b) => b.tables.length - a.tables.length || a.concept.name.localeCompare(b.concept.name),
  );
  for (const c of ordered) {
    add({ id: `c:${c.concept.name}`, kind: 'concept', ref: c.concept.name, r: conceptRadius(c) });
  }
  const links: Link[] = graph.links.map((link) => ({
    source: `c:${link.from}`,
    target: `c:${link.to}`,
    kind: 'relation',
    link,
  }));
  for (const kind of graph.kinds ?? []) {
    links.push({ source: `c:${kind.from}`, target: `c:${kind.to}`, kind: 'broader' });
  }
  for (const table of [...tables].sort((a, b) => a.id.localeCompare(b.id))) {
    const present = graph.concepts.filter((c) => c.tables.includes(table.id));
    if (!present.length && !graph.standaloneTables?.includes(table.id)) continue;
    add({ id: `t:${table.id}`, kind: 'table', ref: table.id, r: 7 });
    const home = graph.home.get(table.id);
    if (home) links.push({ source: `t:${table.id}`, target: `c:${home}`, kind: 'record' });
    else {
      for (const c of present) {
        links.push({ source: `t:${table.id}`, target: `c:${c.concept.name}`, kind: 'mention' });
      }
    }
  }
  const shown = new Set(graph.concepts.map((c) => c.concept.name));
  for (const doc of [...documents].sort((a, b) => a.id.localeCompare(b.id))) {
    const about = doc.concepts.filter((c) => shown.has(c));
    const described = (doc.tables ?? []).filter((id) => at.has(`t:${id}`));
    if (!about.length && !described.length) continue;
    add({ id: `d:${doc.id}`, kind: 'document', ref: doc.id, r: 8 });
    for (const c of about)
      links.push({ source: `d:${doc.id}`, target: `c:${c}`, kind: 'document' });
    for (const table of described)
      links.push({ source: `d:${doc.id}`, target: `t:${table}`, kind: 'document' });
  }
  const seen = new Set<string>();
  for (const c of ordered) {
    for (const term of c.terms) {
      const id = `w:${term.term}`;
      if (!seen.has(id)) {
        seen.add(id);
        add({ id, kind: 'term', ref: term.term, r: 5 });
      }
      links.push({ source: id, target: `c:${c.concept.name}`, kind: 'term' });
    }
  }

  return { nodes, links };
}

/** The laid-out graph: the nodes where the layout left them (x, y in order), and bounds. */
export function assembleLayout(prepared: PreparedLayout, positions: number[]): GraphLayout {
  const nodes = prepared.nodes.map((n, i) => ({
    ...n,
    x: positions[2 * i],
    y: positions[2 * i + 1],
  }));
  const at = new Map(nodes.map((n) => [n.id, n]));
  const edges: GraphEdge[] = prepared.links.map((l, i) => ({
    id: `${l.source}>${l.target}:${i}`,
    kind: l.kind,
    source: at.get(l.source)!,
    target: at.get(l.target)!,
    link: l.link,
  }));
  const pad = 70;
  const xs = nodes.map((n) => n.x);
  const ys = nodes.map((n) => n.y);
  const minX = Math.min(...xs) - pad;
  const minY = Math.min(...ys) - pad;
  return {
    nodes,
    edges,
    bounds: {
      x: minX,
      y: minY,
      width: Math.max(...xs) + pad - minX,
      height: Math.max(...ys) + pad - minY,
    },
  };
}

/** One concept drilled into: the tables that hold it, each with the columns that identify it. */
export type ConceptFocusLayout = {
  centre: { x: number; y: number; r: number };
  cards: FocusCard[];
  links: { table: string; column: string; path: string }[];
  width: number;
  height: number;
};

const GAP = 220;
const CARD_GAP = 14;

export function layoutConceptFocus(
  info: ConceptInfo,
  tables: TableKnowledge[],
): ConceptFocusLayout {
  const byId = new Map(tables.map((t) => [t.id, t]));
  const ordered = [...info.tables].sort(
    (a, b) =>
      Number(info.records.includes(b)) - Number(info.records.includes(a)) || a.localeCompare(b),
  );
  const r = 46;
  const centreX = SIDE_WIDTH + GAP;
  const sides: Record<'left' | 'right', FocusCard[]> = { left: [], right: [] };
  const next = { left: 0, right: 0 };
  ordered.forEach((id, index) => {
    const table = byId.get(id);
    if (!table) return;
    const side = index % 2 === 0 ? 'right' : 'left';
    const columns = info.identifiers.filter((i) => i.table === id).map((i) => i.column);
    const y = next[side];
    const height = FOCUS_HEAD + columns.length * FOCUS_ROW + 10;
    next[side] = y + height + CARD_GAP;
    sides[side].push({
      table,
      side,
      x: side === 'left' ? 0 : centreX + GAP,
      y,
      width: SIDE_WIDTH,
      height,
      rows: columns.map((column, i) => ({
        key: column,
        column,
        scope: [],
        y: y + FOCUS_HEAD + i * FOCUS_ROW + FOCUS_ROW / 2,
      })),
    });
  });
  // The shorter side sits level with the middle of the taller one.
  const height = Math.max(next.left, next.right, r * 2) - CARD_GAP;
  for (const side of ['left', 'right'] as const) {
    const shift = (height - (next[side] - CARD_GAP)) / 2;
    for (const card of sides[side]) {
      card.y += shift;
      for (const row of card.rows) row.y += shift;
    }
  }
  const centre = { x: centreX, y: height / 2, r };
  const cards = [...sides.left, ...sides.right];
  const links = cards.flatMap((card) =>
    card.rows.map((row) => {
      const left = card.side === 'left';
      const ex = left ? card.x + card.width : card.x;
      const sx = centre.x + (left ? -r : r);
      const bend = (ex - sx) * 0.5;
      return {
        table: card.table.id,
        column: row.column,
        path: `M ${sx} ${centre.y} C ${sx + bend} ${centre.y}, ${ex - bend} ${row.y}, ${ex} ${row.y}`,
      };
    }),
  );
  return { centre, cards, links, width: centreX * 2, height };
}
