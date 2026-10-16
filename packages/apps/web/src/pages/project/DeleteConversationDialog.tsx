import { useMutation } from '@tanstack/react-query';
import { Trash2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { ApiError } from '../../lib/api';
import { questionsApi, type Conversation, type ConversationDeleted } from '../../lib/questions';
import './conversation-delete.css';

/**
 * Deleting a conversation, asked first: what goes (the conversation and the answers in
 * it) and what stays (what it taught the project). A refusal is said inside the dialog,
 * in the reader's words when the API's status says which: still answering (409), or not
 * theirs to delete (403).
 */
export function DeleteConversationDialog({
  projectId,
  conversation,
  onClose,
  onDeleted,
}: {
  projectId: string;
  /** The conversation asked about; null: closed. */
  conversation: Conversation | null;
  onClose: () => void;
  onDeleted: (deleted: ConversationDeleted) => void;
}) {
  const { t } = useTranslation('project');
  const remove = useMutation({
    mutationFn: (id: string) => questionsApi.deleteConversation(projectId, id),
    onSuccess: (deleted) => onDeleted(deleted),
  });
  const close = () => {
    remove.reset();
    onClose();
  };
  const refused =
    remove.error instanceof ApiError && remove.error.status === 409
      ? t('conversations.remove.running')
      : remove.error instanceof ApiError && remove.error.status === 403
        ? t('conversations.remove.forbidden')
        : remove.error?.message;
  return (
    <Dialog
      open={conversation !== null}
      title={t('conversations.remove.title')}
      onClose={close}
      className="conversation-delete"
    >
      {conversation && (
        <form
          className="conversation-delete-form"
          onSubmit={(event) => {
            event.preventDefault();
            remove.mutate(conversation.id);
          }}
        >
          <p className="conversation-delete-ask">
            <Trash2 size={16} aria-hidden="true" />
            <span>{t('conversations.remove.confirm', { title: conversation.title })}</span>
          </p>
          <p>{t('conversations.remove.what')}</p>
          <p className="field-hint">{t('conversations.remove.kept')}</p>
          {remove.isError && (
            <p className="form-error" role="alert">
              {refused}
            </p>
          )}
          <div className="conversation-delete-actions">
            <Button variant="ghost" onClick={close}>
              {t('conversations.remove.cancel')}
            </Button>
            <Button type="submit" variant="danger" disabled={remove.isPending}>
              {remove.isPending
                ? t('conversations.remove.deleting')
                : t('conversations.remove.submit')}
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  );
}
