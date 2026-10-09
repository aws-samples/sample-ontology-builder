import { useTranslation } from 'react-i18next';
import { HistoryPicker } from '../../components/HistoryPicker';
import { HeaderPortal } from '../../app/HeaderSlot';
import { locale } from '../../i18n';
import { sinceWhen } from '../../lib/format';
import type { Conversation } from '../../lib/questions';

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
  return (
    <HeaderPortal>
      <HistoryPicker
        items={conversations.map((conversation) => ({
          id: conversation.id,
          title: conversation.title,
          detail: <LastSpoken iso={conversation.updated_at} />,
        }))}
        value={current}
        onPick={onPick}
        onNew={onNew}
        labels={{
          history: t('conversations.history'),
          current: (title) => t('conversations.current', { title }),
          new: t('conversations.new'),
          find: t('conversations.find'),
          none: t('conversations.none'),
          empty: t('conversations.empty'),
          count: t('conversations.count', { count: conversations.length }),
        }}
      />
    </HeaderPortal>
  );
}
