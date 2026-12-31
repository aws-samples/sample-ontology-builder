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
import { heightOf, inView, markElement, markLine, markRows, type Mark } from './thread-place';
import './ui.css';

// Within this of the end, the reader is at the end, and new words follow them there.
const NEAR_PX = 48;
// What came is laid out over a while (its markdown read, a card gliding open): this long
// after the last of it the end is still followed, unless the reader does something there.
const SETTLES_MS = 3000;
// What is read in place begins at most this far down what the thread shows, and this far under
// its edge where that is all there is over it.
const LEAD_DOWN = 0.4;
const LEAD_INSET_PX = 16;

/** Where a thread is followed to: its end, or sooner, where what is read from its first line (a
 *  question back) would lose that line over the top. A reader well past it is led to the end.
 *  `room`: what is kept free under its last line (Reading), which is not read. */
function goal(thread: HTMLElement, first: Element | null | undefined, room = 0): number {
  const end = thread.scrollHeight - room;
  if (!first?.getClientRects().length) return end;
  const inset = parseFloat(getComputedStyle(thread).scrollPaddingTop) || 0;
  const below = first.getBoundingClientRect().top - thread.getBoundingClientRect().top - inset;
  return below < -NEAR_PX ? end : Math.min(end, thread.scrollTop + below);
}

/** Whether its reader is where the thread is followed to, with this much of it shown. */
function follows(
  thread: HTMLElement,
  first: Element | null | undefined,
  { shown = thread.clientHeight, room = 0 } = {},
): boolean {
  const end = thread.scrollHeight - room - shown;
  return Math.min(end, goal(thread, first, room)) - thread.scrollTop < NEAR_PX;
}

/**
 * What of a thread is read where it stands while more comes in around it. Given, whatever is
 * laid out over it (a table before the one being read, a line folded away) or beside it (a
 * panel that takes some of its width) leaves it at the same height on the screen.
 */
export type Reading = {
  /** Which thread it is. Another one is opened at its end, however this one was read. */
  thread?: string | null;
  /** The attribute that names each result, and what in it is read: its table or figures. */
  rows: string;
  values: string;
  /** The answer whose results come in one by one, from its first until it is complete: the
   * reader is led to where they begin, once, and the end is not followed. */
  report?: string;
  /** From where that answer begins to where its results do. */
  lead?: () => { from: Element; to: Element } | null;
  /** An answer is under way: which of its results is read is kept in mind. */
  live?: boolean;
  /** A panel is open beside the thread or over it, which waits as it is. */
  aside?: boolean;
};

/**
 * A conversation that follows what arrives only while its reader is at the end: scrolled
 * up to read, it stays where they are, streaming or not, until they come back down.
 * `grown` lists what makes the thread longer, and `readFirst` finds what is read from its
 * first line; `toEnd` brings the reader back (and is what sending a message does).
 */
export function useStickToBottom<T extends HTMLElement>(
  grown: DependencyList,
  readFirst?: () => Element | null,
  reading?: Reading,
) {
  const box = useRef<T | null>(null);
  const first = useRef(readFirst);
  const kept = useRef(reading);
  useLayoutEffect(() => {
    first.current = readFirst;
    kept.current = reading;
  });
  // Set when the thread appears, which may be after the first render (a new conversation).
  const [shown, setShown] = useState<T | null>(null);
  const [atEnd, setAtEnd] = useState(true);
  const stuck = useRef(true);
  // Whether the end was followed when a panel opened over it or beside it (Reading.aside).
  const followed = useRef(false);
  const settled = useRef(0);
  const top = useRef(0);
  // Kept free under the last line, so that what has just begun can stand at the top.
  const spacer = useRef<HTMLDivElement | null>(null);
  const room = useRef(0);
  // What the reader looks at: the first of these that is still there is what is kept in place.
  const marks = useRef<Mark[]>([]);
  // Where the thread stood, and how long it was, when what is looked at was last put in place.
  const placed = useRef({ at: 0, tall: 0 });
  const known = useRef(new Set<string>());
  const attach = useCallback((element: T | null) => {
    box.current = element;
    setShown(element);
  }, []);

  /** Keeps that in place from now on. The browser's own way of it waits meanwhile: both would
   * move the thread for the same change. */
  const hold = useCallback((next: Mark[]) => {
    marks.current = next;
    if (box.current) box.current.style.overflowAnchor = next.length ? 'none' : '';
  }, []);

  const free = useCallback((height: number) => {
    room.current = spacer.current ? Math.max(0, height) : 0;
    if (spacer.current) spacer.current.style.height = `${room.current}px`;
  }, []);

  /** Puts the thread there, with as much room under a short one as that takes. */
  const moveTo = useCallback(
    (to: number) => {
      const element = box.current;
      if (!element) return;
      const over = () => element.scrollHeight - element.clientHeight - to;
      if (spacer.current && over() <= -1) {
        // One shorter than what it shows does not tell by how much. Made longer, it does.
        free(room.current - over() + element.clientHeight);
        free(room.current - over());
      }
      element.scrollTop = to;
      top.current = element.scrollTop;
      placed.current = { at: element.scrollTop, tall: element.scrollHeight };
    },
    [free],
  );

  /** The room no longer needed under what is shown is given back. */
  const trim = useCallback(() => {
    const element = box.current;
    if (!element || !room.current) return;
    const under = element.scrollHeight - element.clientHeight - element.scrollTop;
    if (under >= 1) free(room.current - under);
  }, [free]);

  /** What the reader looks at now, to be kept there; `pressed`, what they have just used. */
  const look = useCallback(
    (pressed?: Element | null) => {
      const element = box.current;
      const how = kept.current;
      if (!element || !how) return;
      const used = pressed && inView(element, pressed) ? markElement(element, pressed) : null;
      const line = how.aside && !used ? markLine(element) : null;
      const read = how.live && !how.aside ? markRows(element, how.rows, how.values) : [];
      hold([used ?? line ?? [], read].flat());
      // Its height was read with the thread there: only what is scrolled from here on counts.
      placed.current = { at: element.scrollTop, tall: element.scrollHeight };
    },
    [hold],
  );

  /** What the thread was scrolled by since it was last put in place is its reader's: what they
   * looked at is kept from there. That a shorter thread ends sooner is not their scrolling. */
  const scrolled = useCallback(() => {
    const element = box.current;
    if (!element) return;
    const { at, tall } = placed.current;
    const by = element.scrollTop - Math.min(at, element.scrollHeight - element.clientHeight);
    marks.current = marks.current.map((one) => ({ ...one, top: one.top - by }));
    placed.current = { at: element.scrollTop, tall };
  }, []);

  /** Puts what the reader looked at back where it stood; whether it had moved. */
  const keep = useCallback((): boolean => {
    const element = box.current;
    if (!element || !marks.current.length) return false;
    const there = marks.current.filter((one) => heightOf(element, one) !== null);
    if (!there.length) {
      hold([]);
      return false;
    }
    const [one, ...others] = there;
    const by = heightOf(element, one)! - one.top;
    const moved = Math.abs(by) >= 1;
    if (moved) moveTo(element.scrollTop + by);
    // What came in between them has moved the others: they are read where they stand since.
    marks.current = [one, ...others.map((other) => ({ ...other, top: heightOf(element, other)! }))];
    return moved;
  }, [moveTo, hold]);

  const follow = useCallback(() => {
    if (!box.current) return;
    free(0);
    box.current.scrollTop = goal(box.current, first.current?.());
    top.current = box.current.scrollTop;
    look();
  }, [free, look]);

  const toEnd = useCallback(() => {
    stuck.current = true;
    settled.current = performance.now() + SETTLES_MS;
    setAtEnd(true);
    follow();
  }, [follow]);

  const thread = reading?.thread;
  useLayoutEffect(() => {
    stuck.current = true;
    followed.current = false;
    settled.current = performance.now() + SETTLES_MS;
    top.current = box.current?.scrollTop ?? 0;
    known.current = new Set();
    hold([]);
  }, [thread, hold]);

  // Put back with every change, not with the next frame: one that takes something away and one
  // that brings something may both come before it, and the end that the thread had in between
  // would then be taken for where its reader went.
  useLayoutEffect(() => {
    const element = box.current;
    if (!element || stuck.current || !marks.current.length) return;
    scrolled();
    keep();
    placed.current = { at: element.scrollTop, tall: element.scrollHeight };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scrolled, keep, ...grown]);

  // The first results of an answer are led to once, and only a reader who was following it:
  // under them there is room for those that come. A result already read on a card of its own
  // stays where it is when others join it.
  const report = reading?.report;
  const attribute = reading?.rows;
  useLayoutEffect(() => {
    const element = box.current;
    const place = report ? kept.current?.lead?.() : null;
    if (!element || !place) return;
    const before = known.current;
    const joined = [...place.to.querySelectorAll(`[${attribute}]`)].some((one) =>
      before.has(one.getAttribute(attribute!)!),
    );
    if (stuck.current && !joined) {
      const from = (one: Element) =>
        one.getBoundingClientRect().top - element.getBoundingClientRect().top + element.scrollTop;
      moveTo(
        Math.max(
          0,
          from(place.from) - LEAD_INSET_PX,
          from(place.to) - element.clientHeight * LEAD_DOWN,
        ),
      );
    } else keep();
    stuck.current = false;
    look();
  }, [report, attribute, moveTo, keep, look]);
  const aside = Boolean(reading?.aside);
  useLayoutEffect(() => {
    if (aside) {
      followed.current = stuck.current;
      stuck.current = false;
    }
    // The panel takes some of the width as it comes, and gives it back as it goes.
    keep();
    // Still at the end once it is gone, its reader is followed there as before it came.
    if (!aside && followed.current && box.current)
      stuck.current ||= follows(box.current, first.current?.(), { room: room.current });
  }, [aside, keep]);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const read = () => {
      const near = follows(element, first.current?.(), { room: room.current });
      // Going to the end is told a frame late, when more may have come below it: while
      // what came is laid out, only going up leaves the end.
      const up = element.scrollTop < top.current - 2;
      if (up || element.scrollTop > top.current) top.current = element.scrollTop;
      // Read in place, the end is followed again only once the reader asks for it (toEnd).
      const still = Boolean(kept.current?.report || kept.current?.aside);
      if (near || up || performance.now() >= settled.current)
        stuck.current = near && (stuck.current || !still);
      setAtEnd(stuck.current || (still && near));
      // A scroll is told a frame late. With something laid out in between, what was looked at
      // is what the reader scrolled, not what has come in where it was.
      if (marks.current.length && element.scrollHeight !== placed.current.tall) scrolled();
      else {
        trim();
        look();
      }
    };
    element.addEventListener('scroll', read, { passive: true });
    return () => element.removeEventListener('scroll', read);
  }, [shown, trim, look, scrolled]);

  useEffect(() => {
    if (stuck.current) follow();
    settled.current = performance.now() + SETTLES_MS;
    if (attribute && box.current) {
      known.current = new Set(
        [...box.current.querySelectorAll(`[${attribute}]`)].map((one) =>
          one.getAttribute(attribute)!,
        ),
      );
      if (!marks.current.length) look();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown, ...grown]);

  useEffect(() => {
    const element = shown;
    if (!element) return;
    let tall = element.clientHeight;
    const settle = () => {
      // The box under the thread grows with what is written in it: who was at the end still
      // sees the last lines, however long after they came.
      const pushed =
        element.clientHeight !== tall && follows(element, first.current?.(), { shown: tall });
      tall = element.clientHeight;
      if (stuck.current && (pushed || performance.now() < settled.current)) follow();
      else if (!stuck.current && kept.current) {
        keep();
        trim();
        placed.current = { at: element.scrollTop, tall: element.scrollHeight };
        setAtEnd(follows(element, first.current?.(), { room: room.current }));
      }
    };
    const size = new ResizeObserver(settle);
    const watch = () => {
      for (const child of element.children) if (child !== spacer.current) size.observe(child);
      settle();
    };
    // Its own box as well: with less motion its padding changes a frame after its children.
    size.observe(element);
    watch();
    // The button back to the end is one of them: Firefox leaves room for it, then not.
    const children = new MutationObserver(watch);
    children.observe(element, { childList: true });
    // What the reader opens grows downwards from where they pressed.
    const still = ({ type, target }: Event) => {
      settled.current = 0;
      if (type === 'pointerdown' || type === 'keydown')
        look((target as Element).closest?.('button, summary, a, input, select, textarea'));
    };
    const acts = ['pointerdown', 'keydown', 'wheel', 'touchmove'] as const;
    for (const act of acts) element.addEventListener(act, still, { passive: true });
    return () => {
      size.disconnect();
      children.disconnect();
      for (const act of acts) element.removeEventListener(act, still);
    };
  }, [shown, follow, keep, trim, look]);

  return {
    attach,
    atEnd,
    toEnd,
    /** The element under the thread's last line that is given the room it needs (Reading). */
    spacer,
    /** Before what may lay the thread out anew: what is looked at then stays where it is. */
    look,
  };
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
