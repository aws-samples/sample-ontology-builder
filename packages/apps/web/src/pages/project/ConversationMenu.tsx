import {
  useContext,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type Ref,
  type ReactNode,
} from 'react';
import {
  ArrowLeft,
  MessageSquare,
  PanelLeft,
  PanelLeftClose,
  Plus,
  Search,
  ChevronDown,
  Trash2,
} from 'lucide-react';
import { useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import { WorkspaceChromeContext } from '../../app/HeaderSlot';
import { locale } from '../../i18n';
import { sinceWhen } from '../../lib/format';
import type { Conversation, ConversationDeleted } from '../../lib/questions';
import { keys } from '../../lib/query-keys';
import { ConversationActions } from './ConversationActions';
import { DeleteConversationDialog } from './DeleteConversationDialog';
import { DeleteConversationsDialog } from './DeleteConversationsDialog';
import { RenameConversationDialog } from './RenameConversationDialog';
import './conversation-sidebar.css';
import { KnowledgeMark } from '../../components/KnowledgeMark';

function LastSpoken({ iso }: { iso: string }) {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return null;
  return (
    <time
      dateTime={iso}
      title={new Intl.DateTimeFormat(locale(), { dateStyle: 'medium', timeStyle: 'short' }).format(
        at,
      )}
    >
      {sinceWhen(iso, locale())}
    </time>
  );
}

/** Persistent project conversation navigation; narrow screens use the same list in a drawer. */
export function ConversationMenu({
  knowledgePanel,
  projectId,
  ready = true,
  conversations,
  current,
  onPick,
  onNew,
  onDeleted,
}: {
  knowledgePanel?: ReactNode;
  projectId: string;
  ready?: boolean;
  conversations: Conversation[];
  current: string | null;
  onPick: (id: string) => void;
  onNew: () => void;
  onDeleted: (deleted: ConversationDeleted) => void;
}) {
  const { t } = useTranslation('project');
  const queryClient = useQueryClient();
  const chrome = useContext(WorkspaceChromeContext);
  const [collapsed, setCollapsed] = useState(false);
  const [asked, setAsked] = useState<Conversation | null>(null);
  const [renaming, setRenaming] = useState<Conversation | null>(null);
  const [clearing, setClearing] = useState<Conversation[] | null>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [historyOpen, setHistoryOpen] = useState(true);
  const dialogId = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const drawer = useRef<HTMLDivElement>(null);
  const wasOpen = useRef(false);
  useLayoutEffect(() => {
    if (open) {
      const current = drawer.current?.querySelector<HTMLButtonElement>('[aria-current="true"]');
      (
        current ?? drawer.current?.querySelector<HTMLElement>('input, .sidebar-new-chat:enabled')
      )?.focus();
      current?.scrollIntoView({ block: 'nearest' });
    } else if (wasOpen.current) trigger.current?.focus();
    wasOpen.current = open;
  }, [open]);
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
  const walk = (event: KeyboardEvent<HTMLDivElement>) => {
    if ((event.target as Element).closest('.sidebar-account, .sidebar-row-actions')) return;
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
    if (event.key === 'Escape') {
      if (open) {
        event.preventDefault();
        event.stopPropagation();
        close();
      }
      return;
    }
    const stops = [
      ...event.currentTarget.querySelectorAll<HTMLElement>('input, [data-history-stop]'),
    ].filter((node) => !node.closest('[hidden]'));
    if (!stops.length) return;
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
  const content = (ref?: Ref<HTMLDivElement>, inDrawer = false) => (
    <div ref={ref} className="conversation-sidebar-content" onKeyDown={walk}>
      <div className="sidebar-brand-row">
        <Link className="brand" to="/" aria-label="Knoria" onClick={close}>
          <KnowledgeMark drawing={false} />
          <span>Knoria</span>
        </Link>
        {!inDrawer && (
          <button
            type="button"
            className="sidebar-collapse"
            aria-label={t(collapsed ? 'sidebar.expand' : 'sidebar.collapse')}
            title={t(collapsed ? 'sidebar.expand' : 'sidebar.collapse')}
            aria-expanded={!collapsed}
            onClick={() => setCollapsed((value) => !value)}
          >
            {collapsed ? (
              <PanelLeft size={18} aria-hidden="true" />
            ) : (
              <PanelLeftClose size={18} aria-hidden="true" />
            )}
          </button>
        )}
      </div>
      {(!open || inDrawer) && (
        <nav className="sidebar-project-name" aria-label={t('sidebar.navigation')}>
          <Link className="sidebar-projects-link" to="/" data-history-stop onClick={close}>
            <ArrowLeft size={15} aria-hidden="true" />
            {/* The project's own name heads its knowledge card below. */}
            <span>{t('sidebar.projects')}</span>
          </Link>
        </nav>
      )}
      {knowledgePanel && ((inDrawer && open) || (!inDrawer && !open && !collapsed)) && (
        <div className="sidebar-knowledge">{knowledgePanel}</div>
      )}
      <div className="sidebar-conversations">
        <button
          type="button"
          className="sidebar-new-chat"
          aria-label={t('conversations.new')}
          title={t('conversations.new')}
          data-history-stop
          disabled={!ready}
          onClick={start}
        >
          <Plus size={18} aria-hidden="true" />
          <span>{t('conversations.new')}</span>
        </button>
        <section className="sidebar-history" aria-label={t('conversations.history')}>
          <div className="sidebar-history-heading">
            <button
              type="button"
              aria-expanded={historyOpen}
              aria-controls={`${dialogId}-${inDrawer ? 'drawer' : 'rail'}-history`}
              onClick={() => setHistoryOpen((value) => !value)}
            >
              <h2>{t('conversations.history')}</h2>
              <ChevronDown size={15} aria-hidden="true" />
            </button>
            {!(collapsed && !inDrawer) && (
              <button
                type="button"
                className="sidebar-history-clear"
                aria-label={t('conversations.clear.title')}
                title={t('conversations.clear.title')}
                disabled={!ready || !conversations.length}
                onClick={() => setClearing([...conversations])}
              >
                <Trash2 size={14} aria-hidden="true" />
              </button>
            )}
          </div>
          <div
            className="sidebar-history-content"
            id={`${dialogId}-${inDrawer ? 'drawer' : 'rail'}-history`}
            hidden={!historyOpen || (collapsed && !inDrawer)}
          >
            {conversations.length > 0 && (
              <label className="sidebar-history-search">
                <Search size={14} aria-hidden="true" />
                <input
                  type="search"
                  value={query}
                  aria-label={t('conversations.find')}
                  placeholder={t('conversations.find')}
                  onChange={(event) => setQuery(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
                    if (event.key === 'Enter' && shown[0]) {
                      event.preventDefault();
                      choose(shown[0].id);
                    }
                  }}
                />
              </label>
            )}
            {shown.length > 0 && (
              <ul
                className="sidebar-history-list"
                aria-label={t('conversations.count', { count: conversations.length })}
              >
                {shown.map((item) => (
                  <li key={item.id} data-current={item.id === current || undefined}>
                    <button
                      type="button"
                      className="sidebar-history-item"
                      data-history-stop
                      aria-current={item.id === current ? 'true' : undefined}
                      onClick={() => choose(item.id)}
                      title={item.title}
                    >
                      <MessageSquare size={16} aria-hidden="true" />
                      <span>
                        <strong>{item.title}</strong>
                        <LastSpoken iso={item.updated_at} />
                      </span>
                    </button>
                    <ConversationActions
                      title={item.title}
                      onRename={() => setRenaming(item)}
                      onDelete={() => setAsked(item)}
                    />
                  </li>
                ))}
              </ul>
            )}
            {ready && !shown.length && (
              <p className="sidebar-history-empty">
                {t(conversations.length ? 'conversations.none' : 'conversations.empty')}
              </p>
            )}
          </div>
        </section>
      </div>
      {(!open || inDrawer) && <div className="sidebar-shell-controls">{chrome?.controls}</div>}
    </div>
  );
  return (
    <>
      <button
        type="button"
        ref={trigger}
        className="conversation-menu-toggle"
        title={t('sidebar.open')}
        aria-label={t('sidebar.open')}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={dialogId}
        onClick={() => setOpen(true)}
      >
        <PanelLeft size={18} aria-hidden="true" />
      </button>
      <aside
        className="conversation-sidebar"
        data-collapsed={collapsed || undefined}
        aria-label={t('sidebar.title')}
        aria-busy={!ready || undefined}
      >
        {content()}
      </aside>
      <Dialog
        id={dialogId}
        open={open}
        title={t('sidebar.title')}
        onClose={close}
        className="conversation-sidebar-dialog"
      >
        {content(drawer, true)}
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
      {renaming && (
        <RenameConversationDialog
          key={renaming.id}
          projectId={projectId}
          conversation={renaming}
          onClose={() => setRenaming(null)}
          onRenamed={(renamed) => {
            queryClient.setQueryData<{ conversations: Conversation[] }>(
              keys.conversations(projectId),
              (data) =>
                data && {
                  ...data,
                  conversations: data.conversations.map((item) =>
                    item.id === renamed.id ? renamed : item,
                  ),
                },
            );
            void queryClient.invalidateQueries({
              queryKey: keys.conversations(projectId),
              exact: true,
            });
            setRenaming(null);
          }}
        />
      )}
      {clearing && (
        <DeleteConversationsDialog
          projectId={projectId}
          conversations={clearing}
          onClose={() => setClearing(null)}
          onDeleted={onDeleted}
        />
      )}
    </>
  );
}
