import { MoreHorizontal, Trash2 } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

/** Row actions stay outside the scrolling list's clipping area. */
export function ConversationActions({ title, onDelete }: { title: string; onDelete: () => void }) {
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
    <div
      ref={root}
      className="sidebar-row-actions"
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setAt(null);
      }}
      onKeyDown={(event) => {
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
            top: box.bottom + 66 <= window.innerHeight ? box.bottom + 4 : box.top - 62,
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
