import { useEffect, useState, type KeyboardEvent, type RefObject } from 'react';

export type ScrollEdges = { left: boolean; right: boolean };

// Less than this past an edge is the edge: subpixel widths never say there is more.
const SLACK = 2;

/**
 * Whether a box scrolled sideways has more beyond its left and its right edge, followed
 * as it is scrolled and as it or what it holds changes size: for a cue at that edge that
 * there is more, where nothing else would say so (its bar hidden, a column cut off).
 */
export function useScrollEdges(ref: RefObject<HTMLElement | null>): ScrollEdges {
  const [edges, setEdges] = useState<ScrollEdges>({ left: false, right: false });
  useEffect(() => {
    const box = ref.current;
    if (!box) return;
    const read = () => {
      const left = box.scrollLeft > SLACK;
      const right = box.scrollLeft + box.clientWidth < box.scrollWidth - SLACK;
      setEdges((was) => (was.left === left && was.right === right ? was : { left, right }));
    };
    read();
    box.addEventListener('scroll', read, { passive: true });
    const sized = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(read);
    sized?.observe(box);
    if (box.firstElementChild) sized?.observe(box.firstElementChild);
    return () => {
      box.removeEventListener('scroll', read);
      sized?.disconnect();
    };
  }, [ref]);
  return edges;
}

// WebKit focuses a scrollable table without always moving it on arrow keys.
// Leave keyboard shortcuts, text selection and controls inside the table alone.
export function scrollTable(event: KeyboardEvent<HTMLElement>) {
  const frame = event.currentTarget;
  if (
    event.defaultPrevented ||
    event.target !== frame ||
    event.ctrlKey ||
    event.metaKey ||
    event.altKey ||
    event.shiftKey ||
    frame.scrollWidth <= frame.clientWidth + SLACK
  )
    return;
  if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
  event.preventDefault();
  frame.scrollLeft += event.key === 'ArrowRight' ? 64 : -64;
}
