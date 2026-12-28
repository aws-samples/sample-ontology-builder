import { ChevronDown, MessagesSquare, Search, SquarePen, Trash2 } from 'lucide-react';
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from 'react';
import { locale } from '../i18n';
import './history-picker.css';

export type HistoryItem = {
  id: string;
  title: string;
  detail?: ReactNode;
  searchText?: string;
  description?: string;
};

/** What cuts off the list where it hangs: the nearest scrolling area around its control. */
function clippedBy(control: HTMLElement): DOMRect | undefined {
  for (let at = control.parentElement; at && at !== document.body; at = at.parentElement)
    if (getComputedStyle(at).overflowX !== 'visible') return at.getBoundingClientRect();
  return undefined;
}

/**
 * The same glass history control in the header, registration and knowledge versions.
 * `onDelete`: each item has a delete button too (named by `labels.delete`); the panel
 * closes and the caller confirms.
 */
export function HistoryPicker({
  items,
  value,
  labels,
  onPick,
  onNew,
  onDelete,
  disabled = false,
  icon = <MessagesSquare size={15} aria-hidden="true" />,
  fallbackTitle,
  triggerTitle,
  className = '',
}: {
  items: HistoryItem[];
  value: string | null;
  labels: {
    history: string;
    current: (title: string) => string;
    find: string;
    none: string;
    empty: string;
    count: string;
    new?: string;
    delete?: (title: string) => string;
  };
  onPick: (id: string) => void;
  onNew?: () => void;
  onDelete?: (id: string) => void;
  disabled?: boolean;
  icon?: ReactNode;
  fallbackTitle?: string;
  triggerTitle?: string;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const box = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const panelId = useId();
  const countId = useId();
  const selected = items.find((item) => item.id === value);
  const title = triggerTitle ?? selected?.title ?? fallbackTitle;
  const finding = items.length >= 8;
  const words = query.trim().toLocaleLowerCase(locale());
  const shown = words
    ? items.filter((item) =>
        (item.searchText ?? item.title).toLocaleLowerCase(locale()).includes(words),
      )
    : items;
  const close = (back: boolean) => {
    setOpen(false);
    setQuery('');
    if (back) trigger.current?.focus();
  };
  const pick = (id: string) => {
    if (disabled) return;
    onPick(id);
    close(true);
  };
  const startNew = () => {
    if (disabled) return;
    onNew?.();
    if (open) close(true);
  };
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      if (!box.current || !panel.current) return;
      const rect = box.current.getBoundingClientRect();
      const dialog = box.current.closest('dialog')?.getBoundingClientRect();
      // Within the window, its dialog and what scrolls around it: past the last one, a phone
      // cut the list's border and its rows' room off at both sides.
      const clip = clippedBy(box.current);
      const leftEdge = Math.max(12, (dialog?.left ?? 0) + 12, clip?.left ?? 0);
      const rightEdge = Math.min(
        window.innerWidth - 12,
        (dialog?.right ?? window.innerWidth) - 12,
        clip?.right ?? window.innerWidth,
      );
      const width = Math.min(340, rightEdge - leftEdge);
      panel.current.style.width = `${width}px`;
      panel.current.style.left = `${Math.max(leftEdge, Math.min(rect.right - width, rightEdge - width)) - rect.left}px`;
      panel.current.style.right = 'auto';
      const bottomEdge = Math.min(
        window.innerHeight,
        dialog?.bottom ?? window.innerHeight,
        clip?.bottom ?? window.innerHeight,
      );
      panel.current.style.maxHeight = `min(60dvh, 520px, ${Math.max(80, bottomEdge - rect.bottom - 22)}px)`;
    };
    place();
    const now = panel.current?.querySelector<HTMLButtonElement>('li button[aria-current="true"]');
    (
      now ??
      panel.current?.querySelector<HTMLButtonElement>('li button') ??
      panel.current?.querySelector<HTMLButtonElement>('.history-panel-new')
    )?.focus();
    const resized = new ResizeObserver(place);
    if (box.current) resized.observe(box.current);
    window.addEventListener('resize', place);
    return () => {
      resized.disconnect();
      window.removeEventListener('resize', place);
    };
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const away = (event: Event) => {
      if (event instanceof KeyboardEvent) {
        if (event.key !== 'Escape') return;
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
        setQuery('');
        trigger.current?.focus();
      } else if (!box.current?.contains(event.target as Node)) {
        setOpen(false);
        setQuery('');
      }
    };
    document.addEventListener('mousedown', away);
    document.addEventListener('focusin', away);
    document.addEventListener('keydown', away);
    return () => {
      document.removeEventListener('mousedown', away);
      document.removeEventListener('focusin', away);
      document.removeEventListener('keydown', away);
    };
  }, [open]);
  const walk = (event: KeyboardEvent<HTMLDivElement>) => {
    const stops = Array.from(
      panel.current?.querySelectorAll<HTMLElement>(
        'input:not(:disabled), button:not(:disabled):not(.history-delete)',
      ) ?? [],
    );
    if (!stops.length) return;
    const at = stops.indexOf(document.activeElement as HTMLElement);
    const inField = event.target instanceof HTMLInputElement;
    const to =
      event.key === 'ArrowDown'
        ? (at + 1) % stops.length
        : event.key === 'ArrowUp'
          ? (at - 1 + stops.length) % stops.length
          : event.key === 'Home' && !inField
            ? 0
            : event.key === 'End' && !inField
              ? stops.length - 1
              : null;
    if (to === null) return;
    event.preventDefault();
    stops[to]?.focus();
  };
  return (
    // Safari gives a pressed button no focus: it goes to the nearest thing around it that
    // takes it. That is this box, not the window behind it, which would read as leaving.
    <div className={`history-picker ${className}`} ref={box} tabIndex={-1}>
      <div className="history-switch combo-control">
        <button
          ref={trigger}
          type="button"
          className="history-trigger"
          aria-label={title ? labels.current(title) : undefined}
          title={selected?.description ?? title}
          aria-expanded={open}
          aria-controls={open ? panelId : undefined}
          disabled={disabled}
          onClick={() => (open ? close(false) : setOpen(true))}
        >
          {icon}
          <span className="history-title">{title ?? labels.history}</span>
          <ChevronDown className="history-chevron" size={14} aria-hidden="true" />
        </button>
        {onNew && (
          <button
            type="button"
            className="history-new"
            disabled={disabled}
            aria-label={labels.new}
            title={labels.new}
            onClick={startNew}
          >
            <SquarePen size={15} aria-hidden="true" />
          </button>
        )}
      </div>
      {open && (
        <div
          ref={panel}
          id={panelId}
          className="history-panel"
          role="region"
          aria-label={labels.history}
          onKeyDown={walk}
        >
          {onNew && (
            <button
              type="button"
              className="history-panel-new"
              disabled={disabled}
              onClick={startNew}
            >
              <SquarePen size={15} aria-hidden="true" />
              {labels.new}
            </button>
          )}
          {finding && (
            <label className="history-find">
              <Search size={14} aria-hidden="true" />
              <input
                type="search"
                value={query}
                disabled={disabled}
                placeholder={labels.find}
                aria-label={labels.find}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
                  if (event.key === 'Enter' && shown[0]) pick(shown[0].id);
                }}
              />
            </label>
          )}
          {!items.length ? (
            <p className="history-panel-note">{labels.empty}</p>
          ) : (
            <>
              <p className="history-count" id={countId}>
                {labels.count}
              </p>
              {!shown.length ? (
                <p className="history-panel-note">{labels.none}</p>
              ) : (
                <ul aria-labelledby={countId}>
                  {shown.map((item) => (
                    <li key={item.id}>
                      <button
                        type="button"
                        title={item.description ?? item.title}
                        disabled={disabled}
                        aria-current={item.id === value}
                        onClick={() => pick(item.id)}
                      >
                        <span>{item.title}</span>
                        {item.detail}
                      </button>
                      {onDelete && (
                        <button
                          type="button"
                          className="history-delete"
                          disabled={disabled}
                          aria-label={labels.delete?.(item.title)}
                          title={labels.delete?.(item.title)}
                          onClick={() => {
                            // The focus back on the control first: the dialog the caller
                            // opens gives it back there when it closes.
                            close(true);
                            onDelete(item.id);
                          }}
                        >
                          <Trash2 size={13} aria-hidden="true" />
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
