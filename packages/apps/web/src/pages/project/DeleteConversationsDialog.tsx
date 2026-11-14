import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { ApiError } from '../../lib/api';
import { questionsApi, type Conversation, type ConversationDeleted } from '../../lib/questions';
import './conversation-delete.css';

export function DeleteConversationsDialog({
  projectId,
  conversations,
  onClose,
  onDeleted,
}: {
  projectId: string;
  conversations: Conversation[];
  onClose: () => void;
  onDeleted: (deleted: ConversationDeleted) => void;
}) {
  const { t } = useTranslation('project');
  const [remaining, setRemaining] = useState(conversations);
  const [completed, setCompleted] = useState(0);
  const remove = useMutation({
    mutationFn: async () => {
      const failed: { conversation: Conversation; running: boolean }[] = [];
      // Bound concurrent requests and retain failures for retry; every success is
      // reported immediately so an open, deleted thread cannot remain on screen.
      for (const conversation of remaining) {
        try {
          const deleted = await questionsApi.deleteConversation(projectId, conversation.id);
          onDeleted(deleted);
          setCompleted((count) => count + 1);
        } catch (error) {
          failed.push({ conversation, running: error instanceof ApiError && error.status === 409 });
        }
      }
      return failed;
    },
    onSuccess: (failed) => {
      setRemaining(failed.map(({ conversation }) => conversation));
      if (!failed.length) onClose();
    },
  });
  const close = () => {
    if (!remove.isPending) onClose();
  };
  return (
    <Dialog
      open
      title={t('conversations.clear.title')}
      onClose={close}
      className="conversation-delete"
    >
      <form
        className="conversation-delete-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (!remove.isPending) remove.mutate();
        }}
      >
        <p className="conversation-delete-ask">
          {t('conversations.clear.confirm', { count: conversations.length })}
        </p>
        <p>{t('conversations.clear.what')}</p>
        <p className="field-hint">{t('conversations.remove.kept')}</p>
        {(remove.isPending || completed > 0) && (
          <p role="status">
            {t('conversations.clear.progress', { count: completed, total: conversations.length })}
          </p>
        )}
        {!!remove.data?.length && !remove.isPending && (
          <div className="form-error" role="alert">
            <p>{t('conversations.clear.failed', { count: remove.data.length })}</p>
            {remove.data.some(({ running }) => running) && (
              <p>{t('conversations.remove.running')}</p>
            )}
            <ul className="conversation-delete-failures">
              {remove.data.map(({ conversation }) => (
                <li key={conversation.id}>{conversation.title}</li>
              ))}
            </ul>
          </div>
        )}
        <div className="conversation-delete-actions">
          <Button variant="ghost" onClick={close} disabled={remove.isPending}>
            {t('conversations.remove.cancel')}
          </Button>
          <Button type="submit" variant="danger" disabled={remove.isPending}>
            {t(
              remove.isPending
                ? 'conversations.remove.deleting'
                : remove.data?.length
                  ? 'conversations.clear.retry'
                  : 'conversations.clear.submit',
            )}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
