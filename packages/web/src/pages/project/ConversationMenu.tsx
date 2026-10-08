import { Check, ChevronDown, MessagesSquare, Search, SquarePen } from 'lucide-react';
import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { HeaderPortal } from '../../app/HeaderSlot';
import { locale } from '../../i18n';
import { sinceWhen } from '../../lib/format';
import type { Conversation } from '../../lib/questions';

/** From this many conversations on, the list has a box to find one by its title. */
const FIND_FROM = 8;

/** When a conversation was last spoken in, in full, in the reader's language. */
const dayTime = (at: Date) =>
  new Intl.DateTimeFormat(locale(), {
    ...(at.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }),
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(at);

/** How long ago, with the day and time in full beneath the pointer. */
function LastSpoken({ iso }: { iso: string }) {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  return (
    <time dateTime={iso} title={dayTime(at)}>
      {sinceWhen(iso, locale())}
    </time>
  );
}

/**
 * The conversations, in the top bar: one control whose larger part names the conversation
 * open now and shows the list of them, and whose smaller part starts a new one. The list is
 * a disclosure, not a menu: a panel of buttons. Opened, the conversation open now (else the
 * first) has the focus and the arrow keys walk the panel; Escape, a click or focus outside,
 * or a choice close it, and the focus goes back to the control.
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
  const [query, setQuery] = useState('');
  const box = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const panelId = useId();
  const countId = useId();
  const title = conversations.find((c) => c.id === current)?.title;
  const finding = conversations.length >= FIND_FROM;
  const words = query.trim().toLocaleLowerCase(locale());
  const shown = words
    ? conversations.filter((c) => c.title.toLocaleLowerCase(locale()).includes(words))
    : conversations;

  const close = (back: boolean) => {
    setOpen(false);
    setQuery('');
    if (back) trigger.current?.focus();
  };
  const pick = (id: string) => {
    onPick(id);
    close(true);
  };
  const startNew = () => {
    onNew();
    if (open) close(true);
  };

  useEffect(() => {
    if (!open) return;
    const items = panel.current?.querySelectorAll<HTMLButtonElement>('li button');
    const now = panel.current?.querySelector<HTMLButtonElement>('li button[aria-current="true"]');
    const fresh = panel.current?.querySelector<HTMLButtonElement>('.conversation-panel-new');
    (now ?? items?.[0] ?? fresh)?.focus();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const away = (event: Event) => {
      if (event instanceof KeyboardEvent) {
        if (event.key !== 'Escape') return;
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

  // Up and down walk the panel's stops, round; Home and End go to its ends (in the find box
  // they keep moving the caret).
  const walk = (event: KeyboardEvent<HTMLDivElement>) => {
    const stops = Array.from(panel.current?.querySelectorAll<HTMLElement>('input, button') ?? []);
    if (stops.length === 0) return;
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
    <HeaderPortal>
      <div className="conversation-menu" ref={box}>
        <div className="conversation-switch">
          <button
            ref={trigger}
            type="button"
            className="conversation-trigger"
            aria-label={title ? t('conversations.current', { title }) : undefined}
            title={title}
            aria-expanded={open}
            aria-controls={open ? panelId : undefined}
            onClick={() => (open ? close(false) : setOpen(true))}
          >
            <MessagesSquare size={15} aria-hidden="true" />
            <span className="conversation-title">{title ?? t('conversations.history')}</span>
            <ChevronDown className="conversation-chevron" size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="conversation-new"
            aria-label={t('conversations.new')}
            title={t('conversations.new')}
            onClick={startNew}
          >
            <SquarePen size={15} aria-hidden="true" />
          </button>
        </div>
        {open && (
          <div
            ref={panel}
            id={panelId}
            className="conversation-panel"
            role="region"
            aria-label={t('conversations.history')}
            onKeyDown={walk}
          >
            <button type="button" className="conversation-panel-new" onClick={startNew}>
              <SquarePen size={15} aria-hidden="true" />
              {t('conversations.new')}
            </button>
            {finding && (
              <label className="conversation-find">
                <Search size={14} aria-hidden="true" />
                <input
                  type="search"
                  value={query}
                  placeholder={t('conversations.find')}
                  aria-label={t('conversations.find')}
                  onChange={(event) => setQuery(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' && shown[0]) pick(shown[0].id);
                  }}
                />
              </label>
            )}
            {conversations.length === 0 ? (
              <p className="conversation-panel-note">{t('conversations.empty')}</p>
            ) : (
              <>
                <p className="conversation-count" id={countId}>
                  {t('conversations.count', { count: conversations.length })}
                </p>
                {shown.length === 0 ? (
                  <p className="conversation-panel-note">{t('conversations.none')}</p>
                ) : (
                  <ul aria-labelledby={countId}>
                    {shown.map((conversation) => (
                      <li key={conversation.id}>
                        <button
                          type="button"
                          title={conversation.title}
                          aria-current={conversation.id === current}
                          onClick={() => pick(conversation.id)}
                        >
                          <span>{conversation.title}</span>
                          <LastSpoken iso={conversation.updated_at} />
                          {conversation.id === current && <Check size={14} aria-hidden="true" />}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </div>
        )}
      </div>
    </HeaderPortal>
  );
}
