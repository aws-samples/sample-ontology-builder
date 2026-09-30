import { settle, type SettleLink, type SettleNode } from './graph-settle';

// The knowledge graph's force layout, off the page's thread (use-graph-layout.ts).
const scope = self as unknown as {
  onmessage: ((event: MessageEvent<{ nodes: SettleNode[]; links: SettleLink[] }>) => void) | null;
  postMessage: (positions: number[]) => void;
};

scope.onmessage = (event) => scope.postMessage(settle(event.data.nodes, event.data.links));
