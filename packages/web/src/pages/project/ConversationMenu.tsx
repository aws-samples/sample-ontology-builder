import { Check, ChevronDown, History, Plus } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { HeaderPortal } from '../../app/HeaderSlot';
import { locale } from '../../i18n';
import type { Conversation } from '../../lib/questions';

/** When a conversation was last spoken in, in the reader's language (and year when not this one). */
const dayTime = (at: Date) =>
  new Intl.DateTimeFormat(locale(), {
    ...(at.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }),
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(at);

/**
 * Conversation history and a new conversation, in the top bar. The history is a disclosure:
 * a button that shows a list of conversations to open. Opened, the conversation open now
 * (else the first) has the focus; Escape, a click outside or a choice close it, and the
 * focus goes back to the button.
 */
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
  const trigger = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const listId = useId();
  const close = (back: boolean) => {
    setOpen(false);
    if (back) trigger.current?.focus();
  };
  useEffect(() => {
    if (!open) return;
    const items = list.current?.querySelectorAll<HTMLButtonElement>('button');
    const now = list.current?.querySelector<HTMLButtonElement>('button[aria-current="true"]');
    (now ?? items?.[0])?.focus();
  }, [open]);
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
        if (event instanceof KeyboardEvent) trigger.current?.focus();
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
          ref={trigger}
          type="button"
          className="header-button"
          aria-expanded={open}
          aria-controls={open ? listId : undefined}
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
          <div
            ref={list}
            id={listId}
            className="conversation-popover"
            role="region"
            aria-label={t('conversations.history')}
          >
            {conversations.length === 0 ? (
              <p>{t('conversations.empty')}</p>
            ) : (
              <ul>
                {conversations.map((conversation) => (
                  <li key={conversation.id}>
                    <button
                      type="button"
                      aria-current={conversation.id === current}
                      onClick={() => {
                        onPick(conversation.id);
                        close(true);
                      }}
                    >
                      <span>{conversation.title}</span>
                      <small>{dayTime(new Date(conversation.updated_at))}</small>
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
