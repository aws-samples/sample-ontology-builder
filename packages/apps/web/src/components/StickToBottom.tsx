import { ArrowDown } from 'lucide-react';
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type DependencyList,
} from 'react';
import { useTranslation } from 'react-i18next';
import './ui.css';

// Within this of the end, the reader is at the end, and new words follow them there.
const NEAR_PX = 48;
// What came is laid out over a while (its markdown read, a card gliding open): this long
// after the last of it the end is still followed, unless the reader does something there.
const SETTLES_MS = 3000;

/** Where a thread is followed to: its end, or sooner, where what is read from its first line (a
 *  question back) would lose that line over the top. A reader well past it is led to the end. */
function goal(thread: HTMLElement, first: Element | null | undefined): number {
  const end = thread.scrollHeight;
  if (!first?.getClientRects().length) return end;
  const inset = parseFloat(getComputedStyle(thread).scrollPaddingTop) || 0;
  const below = first.getBoundingClientRect().top - thread.getBoundingClientRect().top - inset;
  return below < -NEAR_PX ? end : Math.min(end, thread.scrollTop + below);
}

/** Whether its reader is where the thread is followed to, with this much of it shown. */
function follows(
  thread: HTMLElement,
  first: Element | null | undefined,
  shown = thread.clientHeight,
): boolean {
  return Math.min(thread.scrollHeight - shown, goal(thread, first)) - thread.scrollTop < NEAR_PX;
}

/**
 * A conversation that follows what arrives only while its reader is at the end: scrolled
 * up to read, it stays where they are, streaming or not, until they come back down.
 * `grown` lists what makes the thread longer, and `readFirst` finds what is read from its
 * first line; `toEnd` brings the reader back (and is what sending a message does).
 */
export function useStickToBottom<T extends HTMLElement>(
  grown: DependencyList,
  readFirst?: () => Element | null,
) {
  const box = useRef<T | null>(null);
  const first = useRef(readFirst);
  useLayoutEffect(() => {
    first.current = readFirst;
  });
  // Set when the thread appears, which may be after the first render (a new conversation).
  const [shown, setShown] = useState<T | null>(null);
  const [atEnd, setAtEnd] = useState(true);
  const stuck = useRef(true);
  const settled = useRef(0);
  const top = useRef(0);
  const attach = useCallback((element: T | null) => {
    box.current = element;
    setShown(element);
  }, []);

  const follow = useCallback(() => {
    if (!box.current) return;
    box.current.scrollTop = goal(box.current, first.current?.());
    top.current = box.current.scrollTop;
  }, []);

  const toEnd = useCallback(() => {
    stuck.current = true;
    settled.current = performance.now() + SETTLES_MS;
    setAtEnd(true);
    follow();
  }, [follow]);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const read = () => {
      const near = follows(element, first.current?.());
      // Going to the end is told a frame late, when more may have come below it: while
      // what came is laid out, only going up leaves the end.
      const up = element.scrollTop < top.current - 2;
      if (up || element.scrollTop > top.current) top.current = element.scrollTop;
      if (near || up || performance.now() >= settled.current) stuck.current = near;
      setAtEnd(stuck.current);
    };
    element.addEventListener('scroll', read, { passive: true });
    return () => element.removeEventListener('scroll', read);
  }, [shown]);

  useEffect(() => {
    if (stuck.current) follow();
    settled.current = performance.now() + SETTLES_MS;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown, ...grown]);

  useEffect(() => {
    const element = shown;
    if (!element) return;
    let tall = element.clientHeight;
    const settle = () => {
      // The box under the thread grows with what is written in it: who was at the end still
      // sees the last lines, however long after they came.
      const pushed = element.clientHeight !== tall && follows(element, first.current?.(), tall);
      tall = element.clientHeight;
      if (stuck.current && (pushed || performance.now() < settled.current)) follow();
    };
    const size = new ResizeObserver(settle);
    const watch = () => {
      for (const child of element.children) size.observe(child);
      settle();
    };
    // Its own box as well: with less motion its padding changes a frame after its children.
    size.observe(element);
    watch();
    // The button back to the end is one of them: Firefox leaves room for it, then not.
    const children = new MutationObserver(watch);
    children.observe(element, { childList: true });
    // What the reader opens grows downwards from where they pressed.
    const still = () => {
      settled.current = 0;
    };
    const acts = ['pointerdown', 'keydown', 'wheel', 'touchmove'] as const;
    for (const act of acts) element.addEventListener(act, still, { passive: true });
    return () => {
      size.disconnect();
      children.disconnect();
      for (const act of acts) element.removeEventListener(act, still);
    };
  }, [shown, follow]);

  return { attach, atEnd, toEnd };
}

/** Back to the newest, shown while the reader is scrolled up. */
export function ToEndButton({ shown, onClick }: { shown: boolean; onClick: () => void }) {
  const { t } = useTranslation('common');
  if (!shown) return null;
  return (
    <button type="button" className="to-end" aria-label={t('toEnd')} onClick={onClick}>
      <ArrowDown size={16} aria-hidden="true" />
    </button>
  );
}
