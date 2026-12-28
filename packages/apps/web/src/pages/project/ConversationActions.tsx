import { MoreHorizontal, Pencil, Trash2 } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

/** Row actions stay outside the scrolling list's clipping area. */
export function ConversationActions({
  title,
  onRename,
  onDelete,
}: {
  title: string;
  onRename: () => void;
  onDelete: () => void;
}) {
  const { t } = useTranslation('project');
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const action = useRef<HTMLButtonElement>(null);
  const id = useId();
  useEffect(() => {
    if (!at) return;
    action.current?.focus();
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setAt(null);
    };
    const moved = () => setAt(null);
    document.addEventListener('pointerdown', outside);
    window.addEventListener('resize', moved);
    window.addEventListener('scroll', moved, true);
    return () => {
      document.removeEventListener('pointerdown', outside);
      window.removeEventListener('resize', moved);
      window.removeEventListener('scroll', moved, true);
    };
  }, [at]);
  return (
    // Safari gives a pressed button no focus: it goes to the nearest thing around it that
    // takes it. On a phone that was the drawer, which read as leaving this menu.
    <div
      ref={root}
      className="sidebar-row-actions"
      tabIndex={-1}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setAt(null);
      }}
      onKeyDown={(event) => {
        if (at && ['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
          event.preventDefault();
          event.stopPropagation();
          const items = [
            ...event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'),
          ];
          const index = items.indexOf(document.activeElement as HTMLButtonElement);
          const next =
            event.key === 'Home'
              ? 0
              : event.key === 'End'
                ? items.length - 1
                : (index + (event.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length;
          items[next]?.focus();
        }
        if (event.key === 'Escape' && at) {
          event.preventDefault();
          event.stopPropagation();
          setAt(null);
          trigger.current?.focus();
        }
      }}
    >
      <button
        ref={trigger}
        type="button"
        className="sidebar-history-more"
        aria-label={t('conversations.more', { title })}
        title={t('conversations.more', { title })}
        aria-haspopup="menu"
        aria-expanded={Boolean(at)}
        aria-controls={at ? id : undefined}
        onClick={() => {
          if (at) {
            setAt(null);
            return;
          }
          const box = trigger.current!.getBoundingClientRect();
          setAt({
            left: Math.max(8, Math.min(box.right - 160, window.innerWidth - 168)),
            top: box.bottom + 100 <= window.innerHeight ? box.bottom + 4 : box.top - 96,
          });
        }}
      >
        <MoreHorizontal size={16} aria-hidden="true" />
      </button>
      {at && (
        <div id={id} className="sidebar-history-menu" role="menu" aria-label={title} style={at}>
          <button
            ref={action}
            type="button"
            role="menuitem"
            aria-label={t('conversations.rename.action', { title })}
            onClick={() => {
              setAt(null);
              trigger.current?.focus();
              onRename();
            }}
          >
            <Pencil size={15} aria-hidden="true" />
            <span>{t('conversations.rename.title')}</span>
          </button>
          <button
            type="button"
            role="menuitem"
            data-danger
            aria-label={t('conversations.delete', { title })}
            onClick={() => {
              setAt(null);
              trigger.current?.focus();
              onDelete();
            }}
          >
            <Trash2 size={15} aria-hidden="true" />
            <span>{t('conversations.remove.submit')}</span>
          </button>
        </div>
      )}
    </div>
  );
}
