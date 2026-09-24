import { ArrowUpRight, X } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import './glass-layers.css';

export type Anchor = { left: number; top: number; right: number; bottom: number };

export function anchorOf(element: Element): Anchor {
  const r = element.getBoundingClientRect();
  return { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
}

const GAP = 12;
const MARGIN = 16;

/**
 * The second layer: a glass card grown beside what was pressed, with the few things
 * worth knowing about it and a way further in. Escape or a press outside closes it.
 */
export function Popover({
  anchor,
  title,
  kicker,
  onClose,
  onExpand,
  expandLabel = '펼쳐 보기',
  attention = false,
  width = 340,
  children,
}: {
  anchor: Anchor;
  title: ReactNode;
  kicker?: ReactNode;
  onClose: () => void;
  onExpand?: () => void;
  expandLabel?: string;
  attention?: boolean;
  width?: number;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<{ left: number; top: number } | null>(null);

  // Beside the anchor where there is room (right, else left), kept inside the window.
  useLayoutEffect(() => {
    const height = ref.current?.offsetHeight ?? 300;
    const right = anchor.right + GAP;
    const left =
      right + width + MARGIN <= window.innerWidth
        ? right
        : Math.max(MARGIN, anchor.left - GAP - width);
    const top = Math.min(Math.max(MARGIN, anchor.top - 8), window.innerHeight - height - MARGIN);
    setPlace({ left, top: Math.max(MARGIN, top) });
  }, [anchor, width]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && onClose();
    const onDown = (event: PointerEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) onClose();
    };
    window.addEventListener('keydown', onKey);
    // After the press that opened it has finished.
    const timer = window.setTimeout(() => window.addEventListener('pointerdown', onDown), 0);
    ref.current?.focus();
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('pointerdown', onDown);
      window.clearTimeout(timer);
    };
  }, [onClose]);

  return (
    <div
      ref={ref}
      role="dialog"
      aria-modal="false"
      aria-label={typeof title === 'string' ? title : undefined}
      tabIndex={-1}
      className={`glass glass-popover${attention ? ' attention' : ''}`}
      style={{
        width,
        left: place?.left ?? -9999,
        top: place?.top ?? -9999,
      }}
    >
      <header className="popover-head">
        <div>
          {kicker && <p className="section-label">{kicker}</p>}
          <h3>{title}</h3>
        </div>
        <div className="popover-actions">
          {onExpand && (
            <button
              type="button"
              className="popover-expand"
              aria-label={expandLabel}
              title={expandLabel}
              onClick={onExpand}
            >
              <ArrowUpRight size={17} aria-hidden="true" />
            </button>
          )}
          <button type="button" className="popover-close" aria-label="닫기" onClick={onClose}>
            <X size={15} aria-hidden="true" />
          </button>
        </div>
      </header>
      <div className="popover-body">{children}</div>
    </div>
  );
}
