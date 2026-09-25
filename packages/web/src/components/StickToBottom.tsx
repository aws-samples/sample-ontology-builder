import { ArrowDown } from 'lucide-react';
import { useCallback, useEffect, useRef, useState, type DependencyList } from 'react';
import { useTranslation } from 'react-i18next';
import './ui.css';

// Within this of the end, the reader is at the end, and new words follow them there.
const NEAR_PX = 48;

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
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown, ...grown]);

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
