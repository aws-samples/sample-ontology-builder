import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Check, History, MessageSquare, Search, SquarePen, Trash2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { Button } from '../../components/Button';
import './conversation-history.css';
import '../../components/popup-scroll.css';
import { HeaderPortal } from '../../app/HeaderSlot';
import { locale } from '../../i18n';
import { sinceWhen } from '../../lib/format';
import type { Conversation, ConversationDeleted } from '../../lib/questions';
import { DeleteConversationDialog } from './DeleteConversationDialog';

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

/** An icon in the header opens the conversation library in a focused dialog. */
export function ConversationMenu({
  projectId,
  ready = true,
  conversations,
  current,
  onPick,
  onNew,
  onDeleted,
}: {
  projectId: string;
  ready?: boolean;
  conversations: Conversation[];
  current: string | null;
  onPick: (id: string) => void;
  onNew: () => void;
  onDeleted: (deleted: ConversationDeleted) => void;
}) {
  const { t } = useTranslation('project');
  const [asked, setAsked] = useState<Conversation | null>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const wasOpen = useRef(false);
  const contentId = useId();
  const title = conversations.find((item) => item.id === current)?.title;
  const words = query.trim().toLocaleLowerCase(locale());
  const shown = conversations.filter((item) =>
    item.title.toLocaleLowerCase(locale()).includes(words),
  );
  const close = () => {
    setOpen(false);
    setQuery('');
  };
  const choose = (id: string) => {
    close();
    onPick(id);
  };
  const start = () => {
    close();
    onNew();
  };
  useLayoutEffect(() => {
    if (open) {
      const active = panel.current?.querySelector<HTMLButtonElement>('[aria-current="true"]');
      (active ?? panel.current?.querySelector<HTMLInputElement>('input'))?.focus();
      active?.scrollIntoView({ block: 'nearest' });
    } else if (wasOpen.current) trigger.current?.focus();
    wasOpen.current = open;
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const dialog = panel.current?.closest('dialog');
    const outside = (event: MouseEvent) => {
      if (!dialog || event.target !== dialog) return;
      const box = dialog.getBoundingClientRect();
      if (
        event.clientX < box.left ||
        event.clientX > box.right ||
        event.clientY < box.top ||
        event.clientY > box.bottom
      ) {
        setOpen(false);
        setQuery('');
      }
    };
    dialog?.addEventListener('click', outside);
    return () => dialog?.removeEventListener('click', outside);
  }, [open]);
  const walk = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    const stops = [
      ...(panel.current?.querySelectorAll<HTMLElement>('input, [data-history-stop]') ?? []),
    ];
    const at = stops.indexOf(document.activeElement as HTMLElement);
    const input = event.target instanceof HTMLInputElement;
    const next =
      event.key === 'ArrowDown'
        ? (at + 1) % stops.length
        : event.key === 'ArrowUp'
          ? (at - 1 + stops.length) % stops.length
          : event.key === 'Home' && !input
            ? 0
            : event.key === 'End' && !input
              ? stops.length - 1
              : null;
    if (next !== null) {
      event.preventDefault();
      stops[next]?.focus();
    }
  };
  return (
    <>
      <HeaderPortal name="conversation" ready={ready}>
        <div className="conversation-header-actions">
          <button
            type="button"
            className="conversation-header-button"
            aria-label={t('conversations.new')}
            title={t('conversations.new')}
            onClick={start}
          >
            <SquarePen size={17} aria-hidden="true" />
          </button>
          <button
            ref={trigger}
            type="button"
            className="conversation-header-button"
            aria-label={t('conversations.history')}
            title={title ? t('conversations.current', { title }) : t('conversations.history')}
            aria-haspopup="dialog"
            aria-expanded={open}
            aria-controls={open ? contentId : undefined}
            onClick={() => setOpen(true)}
          >
            <History size={17} aria-hidden="true" />
          </button>
        </div>
      </HeaderPortal>
      <Dialog
        open={open}
        id={contentId}
        title={t('conversations.history')}
        onClose={close}
        className="conversation-history-dialog"
      >
        <div ref={panel} className="conversation-history-content" onKeyDown={walk}>
          <div className="conversation-history-toolbar">
            <span>{t('conversations.count', { count: conversations.length })}</span>
            <Button variant="secondary" data-history-stop onClick={start}>
              <SquarePen size={15} aria-hidden="true" />
              {t('conversations.new')}
            </Button>
          </div>
          <label className="conversation-history-search">
            <Search size={16} aria-hidden="true" />
            <input
              type="search"
              value={query}
              aria-label={t('conversations.find')}
              placeholder={t('conversations.find')}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
                if (event.key === 'Enter' && shown[0]) choose(shown[0].id);
              }}
            />
          </label>
          <ul
            className="conversation-history-list"
            aria-label={t('conversations.count', { count: conversations.length })}
          >
            {shown.map((item) => (
              <li key={item.id} data-current={item.id === current || undefined}>
                <button
                  type="button"
                  className="conversation-history-item"
                  data-history-stop
                  aria-current={item.id === current ? 'true' : undefined}
                  onClick={() => choose(item.id)}
                  title={item.title}
                >
                  <MessageSquare size={17} aria-hidden="true" />
                  <span className="conversation-history-copy">
                    <strong>{item.title}</strong>
                    <LastSpoken iso={item.updated_at} />
                  </span>
                  {item.id === current && (
                    <span className="conversation-history-current">
                      <Check size={12} aria-hidden="true" />
                      {t('conversations.active')}
                    </span>
                  )}
                </button>
                <button
                  type="button"
                  className="conversation-history-delete"
                  aria-label={t('conversations.delete', { title: item.title })}
                  title={t('conversations.delete', { title: item.title })}
                  onClick={() => setAsked(item)}
                >
                  <Trash2 size={15} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
          {!shown.length && (
            <p className="conversation-history-empty">
              {t(conversations.length ? 'conversations.none' : 'conversations.empty')}
            </p>
          )}
        </div>
      </Dialog>
      <DeleteConversationDialog
        projectId={projectId}
        conversation={asked}
        onClose={() => setAsked(null)}
        onDeleted={(deleted) => {
          setAsked(null);
          close();
          onDeleted(deleted);
        }}
      />
    </>
  );
}
