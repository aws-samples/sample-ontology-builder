// Where a reader is in a scrolled thread, told by something they are looking at, so that it can
// be put back at the same height after the thread is laid out anew: a table that came in over
// it, a panel that made the thread narrower. Positions only; nothing here moves the thread.

/** Something in the thread, and how far under the thread's upper edge it stands. */
export type Mark = { find: () => Element | Range | null; top: number };

const upper = (thread: Element) => thread.getBoundingClientRect().top;

/** How far under the thread's upper edge it stands now; null where it is no longer drawn. */
export function heightOf(thread: Element, { find }: Mark): number | null {
  const found = find();
  const box = found?.getClientRects()[0];
  return box ? box.top - upper(thread) : null;
}

const marked = (thread: Element, find: Mark['find']): Mark | null => {
  const top = heightOf(thread, { find, top: 0 });
  return top === null ? null : { find, top };
};

export const markElement = (thread: Element, element: Element): Mark | null =>
  marked(thread, () => (element.isConnected ? element : null));

/** Whether any of it is within what the thread shows. */
export function inView(thread: Element, element: Element): boolean {
  const view = thread.getBoundingClientRect();
  const box = element.getBoundingClientRect();
  return box.height > 0 && box.bottom > view.top + 8 && box.top < view.bottom - 8;
}

/**
 * The rows being read among those the thread keeps in place (`rows`, each with an id in that
 * attribute; `values`, the figures or table inside): those under the pointer, else where the
 * focus is, else the first in view. After them what is kept should they be taken away: the
 * others in view, which are where they were, then the same rows found again by their id (a card
 * that becomes part of a report has other elements for them).
 */
export function markRows(thread: Element, rows: string, values: string): Mark[] {
  const shown = [...thread.querySelectorAll(`[${rows}]`)].filter((one) => inView(thread, one));
  const one =
    shown.find((each) => each.matches(':hover')) ??
    shown.find((each) => each.contains(document.activeElement)) ??
    shown[0];
  if (!one) return [];
  const id = CSS.escape(one.getAttribute(rows)!);
  const read = (row: Element | null) => row?.querySelector(values) ?? row;
  const itself = (row: Element) => marked(thread, () => (row.isConnected ? read(row) : null));
  return [
    itself(one),
    ...shown.filter((other) => other !== one).map(itself),
    marked(thread, () => read(one.isConnected ? one : thread.querySelector(`[${rows}="${id}"]`))),
  ].filter((mark) => mark !== null);
}

type Caret = { offsetNode: Node; offset: number };
type CaretDocument = {
  caretPositionFromPoint?: (x: number, y: number) => Caret | null;
  caretRangeFromPoint?: (x: number, y: number) => Range | null;
};

function textAt(x: number, y: number): { node: Text; at: number } | null {
  const from = document as unknown as CaretDocument;
  const caret = from.caretPositionFromPoint?.(x, y);
  const range = caret === undefined ? from.caretRangeFromPoint?.(x, y) : undefined;
  const node = caret?.offsetNode ?? range?.startContainer;
  if (!(node instanceof Text) || !node.data.trim()) return null;
  return { node, at: Math.min(caret?.offset ?? range!.startOffset, node.length - 1) };
}

/** The first line of the thread in full view: its words, not the paragraph they are in, which
 * may begin far over the edge and be more lines tall once the thread is narrower. */
export function markLine(thread: Element): Mark | null {
  const view = thread.getBoundingClientRect();
  for (const down of [14, 34, 58, 90, 130])
    for (const across of [0.5, 0.12, 0.85]) {
      const [x, y] = [view.left + view.width * across, view.top + down];
      const found = textAt(x, y);
      if (found && thread.contains(found.node)) {
        const { node, at } = found;
        return marked(thread, () => {
          if (!node.isConnected || at >= node.length) return null;
          const letter = document.createRange();
          letter.setStart(node, at);
          letter.setEnd(node, at + 1);
          return letter;
        });
      }
    }
  const first = document.elementFromPoint?.(view.left + view.width / 2, view.top + 20);
  return first && first !== thread && thread.contains(first) ? markElement(thread, first) : null;
}
