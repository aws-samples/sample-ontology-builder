import { Check, ChevronDown, History, Plus } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { HeaderPortal } from '../../app/HeaderSlot';
import type { Conversation } from '../../lib/questions';

const dayTime = new Intl.DateTimeFormat('ko', {
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
});

/** Conversation history and a new conversation, in the top bar. */
export function ConversationMenu({
  conversations,
  current,
  onPick,
  onNew,
}: {
  conversations: Conversation[];
  current: string | null;
  onPick: (id: string) => void;
  onNew: () => void;
}) {
  const { t } = useTranslation('project');
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const title = conversations.find((c) => c.id === current)?.title;
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent | KeyboardEvent) => {
      if (
        event instanceof KeyboardEvent
          ? event.key === 'Escape'
          : !box.current?.contains(event.target as Node)
      ) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', close);
    };
  }, [open]);

  return (
    <HeaderPortal>
      <div className="conversation-menu" ref={box}>
        <button
          type="button"
          className="header-button"
          aria-expanded={open}
          aria-haspopup="menu"
          onClick={() => setOpen((v) => !v)}
        >
          <History size={15} aria-hidden="true" />
          <span className="conversation-current">{title ?? t('conversations.history')}</span>
          {conversations.length > 0 && <small>{conversations.length}</small>}
          <ChevronDown size={14} aria-hidden="true" />
        </button>
        <button type="button" className="header-button header-button-primary" onClick={onNew}>
          <Plus size={15} aria-hidden="true" />
          <span className="header-label">{t('conversations.new')}</span>
        </button>
        {open && (
          <div className="conversation-popover" role="menu" aria-label={t('conversations.history')}>
            {conversations.length === 0 ? (
              <p>{t('conversations.empty')}</p>
            ) : (
              <ul>
                {conversations.map((conversation) => (
                  <li key={conversation.id}>
                    <button
                      type="button"
                      role="menuitem"
                      aria-current={conversation.id === current}
                      onClick={() => {
                        onPick(conversation.id);
                        setOpen(false);
                      }}
                    >
                      <span>{conversation.title}</span>
                      <small>{dayTime.format(new Date(conversation.updated_at))}</small>
                      {conversation.id === current && <Check size={14} aria-hidden="true" />}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </HeaderPortal>
  );
}
