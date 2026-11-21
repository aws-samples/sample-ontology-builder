/**
 * Character spans of a markdown text (a document's evidence: where its quote is in the
 * text) marked on the rendered words: a rehype step that cuts each text node at the
 * spans' ends and wraps what they cover in <mark>, by the offsets the parser keeps for
 * every node. Overlapping spans cut the words at every end; each piece takes the spans
 * covering it, the active one leading.
 */

export type TextMark = { start: number; end: number; id: string; active: boolean };

type Node = {
  type: string;
  value?: string;
  tagName?: string;
  properties?: Record<string, unknown>;
  children?: Node[];
  position?: { start: { offset?: number }; end: { offset?: number } };
};

function pieces(node: Node, marks: TextMark[]): Node[] {
  const from = node.position?.start.offset;
  const to = node.position?.end.offset;
  const value = node.value ?? '';
  if (from === undefined || to === undefined) return [node];
  const inside = marks.filter((m) => m.start < to && m.end > from);
  if (!inside.length) return [node];
  const wrap = (text: string, at: number, covering: TextMark[]): Node => {
    const lead = covering.find((m) => m.active) ?? covering[0];
    return {
      type: 'element',
      tagName: 'mark',
      properties: {
        dataMark: lead.id,
        dataActive: String(lead.active),
        ...(lead.active && at === lead.start ? { dataFirst: 'true' } : {}),
      },
      children: [{ type: 'text', value: text }],
    };
  };
  // An escaped or entity-written text is not its source's length: marked whole.
  if (to - from !== value.length) return [wrap(value, from, inside)];
  const cuts = new Set([from, to]);
  for (const m of inside) {
    cuts.add(Math.max(from, m.start));
    cuts.add(Math.min(to, m.end));
  }
  const points = [...cuts].sort((a, b) => a - b);
  const out: Node[] = [];
  for (let i = 0; i < points.length - 1; i++) {
    const [a, b] = [points[i], points[i + 1]];
    const text = value.slice(a - from, b - from);
    const covering = inside.filter((m) => m.start <= a && m.end >= b);
    out.push(covering.length ? wrap(text, a, covering) : { type: 'text', value: text });
  }
  return out;
}

export function rehypeMarks(marks: TextMark[]) {
  return () => (tree: Node) => {
    const walk = (node: Node) => {
      if (!node.children) return;
      node.children = node.children.flatMap((child) =>
        child.type === 'text' ? pieces(child, marks) : (walk(child), [child]),
      );
    };
    walk(tree);
  };
}
