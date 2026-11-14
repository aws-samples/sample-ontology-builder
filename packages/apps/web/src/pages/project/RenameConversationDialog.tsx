import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { ApiError } from '../../lib/api';
import { questionsApi, type Conversation } from '../../lib/questions';
import './conversation-delete.css';

export function RenameConversationDialog({
  projectId,
  conversation,
  onClose,
  onRenamed,
}: {
  projectId: string;
  conversation: Conversation;
  onClose: () => void;
  onRenamed: (conversation: Conversation) => void;
}) {
  const { t } = useTranslation('project');
  const [title, setTitle] = useState(conversation.title);
  const rename = useMutation({
    mutationFn: () => questionsApi.renameConversation(projectId, conversation.id, title.trim()),
    onSuccess: onRenamed,
  });
  const close = () => {
    if (!rename.isPending) onClose();
  };
  return (
    <Dialog
      open
      title={t('conversations.rename.title')}
      onClose={close}
      className="conversation-delete"
    >
      <form
        className="conversation-delete-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (title.trim() && !rename.isPending) rename.mutate();
        }}
      >
        <label className="conversation-rename-field">
          <span>{t('conversations.rename.label')}</span>
          <input
            value={title}
            maxLength={120}
            required
            disabled={rename.isPending}
            onFocus={(event) => event.currentTarget.select()}
            onChange={(event) => setTitle(event.target.value)}
            onKeyDown={(event) => {
              if (
                event.key === 'Enter' &&
                (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229)
              ) {
                event.preventDefault();
              }
            }}
          />
        </label>
        {rename.isError && (
          <p className="form-error" role="alert">
            {rename.error instanceof ApiError && rename.error.status === 403
              ? t('conversations.rename.forbidden')
              : t('conversations.rename.failed')}
          </p>
        )}
        <div className="conversation-delete-actions">
          <Button variant="ghost" onClick={close} disabled={rename.isPending}>
            {t('conversations.remove.cancel')}
          </Button>
          <Button type="submit" disabled={!title.trim() || rename.isPending}>
            {t(rename.isPending ? 'conversations.rename.saving' : 'conversations.rename.save')}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
