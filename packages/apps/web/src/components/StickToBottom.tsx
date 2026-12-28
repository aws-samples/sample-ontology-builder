import { ArrowDown } from 'lucide-react';
import { useCallback, useEffect, useRef, useState, type DependencyList } from 'react';
import { useTranslation } from 'react-i18next';
import './ui.css';

// Within this of the end, the reader is at the end, and new words follow them there.
const NEAR_PX = 48;
// What came is laid out over a while (its markdown read, a card gliding open): this long
// after the last of it the end is still followed, unless the reader does something there.
const SETTLES_MS = 3000;

/**
 * A conversation that follows what arrives only while its reader is at the end: scrolled
 * up to read, it stays where they are, streaming or not, until they come back down.
 * `grown` lists what makes the thread longer; `toEnd` brings the reader back (and is
 * what sending a message does).
 */
export function useStickToBottom<T extends HTMLElement>(grown: DependencyList) {
  const box = useRef<T | null>(null);
  // Set when the thread appears, which may be after the first render (a new conversation).
  const [shown, setShown] = useState<T | null>(null);
  const [atEnd, setAtEnd] = useState(true);
  const stuck = useRef(true);
  const settled = useRef(0);
  const attach = useCallback((element: T | null) => {
    box.current = element;
    setShown(element);
  }, []);

  const toEnd = useCallback(() => {
    stuck.current = true;
    setAtEnd(true);
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, []);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    const read = () => {
      const near = element.scrollHeight - element.scrollTop - element.clientHeight < NEAR_PX;
      stuck.current = near;
      setAtEnd(near);
    };
    element.addEventListener('scroll', read, { passive: true });
    return () => element.removeEventListener('scroll', read);
  }, [shown]);

  useEffect(() => {
    const element = box.current;
    if (element && stuck.current) element.scrollTop = element.scrollHeight;
    settled.current = performance.now() + SETTLES_MS;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown, ...grown]);

  useEffect(() => {
    const element = shown;
    if (!element) return;
    const size = new ResizeObserver(() => {
      if (stuck.current && performance.now() < settled.current)
        element.scrollTop = element.scrollHeight;
    });
    const watch = () => {
      for (const child of element.children) size.observe(child);
    };
    watch();
    const added = new MutationObserver(watch);
    added.observe(element, { childList: true });
    // What the reader opens grows downwards from where they pressed.
    const still = () => {
      settled.current = 0;
    };
    const acts = ['pointerdown', 'keydown', 'wheel', 'touchmove'] as const;
    for (const act of acts) element.addEventListener(act, still, { passive: true });
    return () => {
      size.disconnect();
      added.disconnect();
      for (const act of acts) element.removeEventListener(act, still);
    };
  }, [shown]);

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
