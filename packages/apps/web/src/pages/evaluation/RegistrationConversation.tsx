import {
  ArrowUp,
  Check,
  FileText,
  MessageSquare,
  Paperclip,
  Square,
  UploadCloud,
} from 'lucide-react';
import { useEffect, useRef, useState, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { ToEndButton, useStickToBottom } from '../../components/StickToBottom';
import type { RegistrationSession } from '../../lib/evaluation-imports';
import { jobError } from '../../lib/jobs';

export function RegistrationConversation({
  sessionId,
  files,
  messages,
  pending,
  live,
  message,
  phase,
  busy,
  stopping,
  composer,
  onMessage,
  onSend,
  onAddFiles,
  onDropFiles,
  onStop,
}: {
  sessionId: string | null;
  files: RegistrationSession['files'];
  messages: RegistrationSession['messages'];
  pending: string;
  live: string;
  message: string;
  phase: string;
  busy: boolean;
  stopping: boolean;
  composer: RefObject<HTMLTextAreaElement | null>;
  onMessage: (text: string) => void;
  onSend: () => void;
  onAddFiles: () => void;
  onDropFiles: (files: File[]) => void;
  onStop?: () => void;
}) {
  const { t } = useTranslation('evaluation');
  const [dragging, setDragging] = useState(false);
  const content = useRef<HTMLDivElement>(null);
  const last = messages.at(-1);
  const { attach, atEnd, toEnd } = useStickToBottom<HTMLDivElement>([
    sessionId,
    messages.length,
    last?.at,
    live,
    pending,
  ]);
  useEffect(() => toEnd(), [sessionId, toEnd]);
  useEffect(() => {
    if (!content.current) return;
    const resized = new ResizeObserver(() => {
      if (atEnd) toEnd();
    });
    resized.observe(content.current);
    return () => resized.disconnect();
  }, [atEnd, toEnd]);
  const send = () => {
    if (busy || !message.trim()) return;
    toEnd();
    onSend();
  };
  return (
    <section
      className="registration-conversation"
      aria-label={t('registration.conversation')}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes('Files')) return;
        event.preventDefault();
        if (!busy) setDragging(true);
      }}
      onDragLeave={(event) => {
        if (
          !(event.relatedTarget instanceof Node) ||
          !event.currentTarget.contains(event.relatedTarget)
        )
          setDragging(false);
      }}
      onDrop={(event) => {
        if (!event.dataTransfer.files.length) return;
        event.preventDefault();
        setDragging(false);
        if (!busy) onDropFiles(Array.from(event.dataTransfer.files));
      }}
    >
      <header className="registration-pane-header">
        <h3>
          <MessageSquare size={17} aria-hidden="true" />
          {t('registration.assistant')}
        </h3>
        <Button variant="secondary" disabled={busy} onClick={onAddFiles}>
          <Paperclip size={15} aria-hidden="true" />
          {t('registration.addFiles')}
        </Button>
      </header>
      {!!files.length && (
        <div
          className="registration-attachments"
          role="group"
          aria-label={t('registration.attachedFiles')}
        >
          {files.map((file) => (
            <button
              key={file.id}
              type="button"
              title={file.name}
              onClick={onAddFiles}
              disabled={busy}
            >
              <FileText size={13} aria-hidden="true" />
              <span>{file.name}</span>
              {file.ready && <Check size={13} aria-hidden="true" />}
            </button>
          ))}
        </div>
      )}
      <div className="registration-thread">
        <div
          ref={attach}
          className="registration-messages"
          role="region"
          tabIndex={0}
          aria-label={t('registration.messages')}
        >
          <div ref={content} className="registration-turns">
            {!messages.length && !pending && !live && (
              <div className="registration-chat-empty">
                <MessageSquare size={28} aria-hidden="true" />
                <h4>{t('registration.chatTitle')}</h4>
                <p>{t('registration.chatHint')}</p>
              </div>
            )}
            {messages.map((item, index) => (
              <article key={`${index}:${item.at}`} data-role={item.role}>
                <small>
                  {t(item.role === 'user' ? 'registration.you' : 'registration.assistant')}
                </small>
                <ModelMarkdown text={item.role === 'assistant' ? jobError(item.text) : item.text} />
              </article>
            ))}
            {pending && (
              <article data-role="user">
                <small>{t('registration.you')}</small>
                <ModelMarkdown text={pending} />
              </article>
            )}
            {live && !(last?.role === 'assistant' && last.text === live) && (
              <article data-role="assistant">
                <small>{t('registration.assistant')}</small>
                <ModelMarkdown text={jobError(live)} />
              </article>
            )}
          </div>
        </div>
        <ToEndButton shown={!atEnd} onClick={toEnd} />
      </div>
      <div className="registration-compose-area">
        {(busy || phase) && (
          <div className="registration-working" role="status">
            <span className="activity-dot" />
            <span title={phase}>{phase || t('registration.preparing')}</span>
          </div>
        )}
        <form
          className="registration-composer"
          onSubmit={(event) => {
            event.preventDefault();
            send();
          }}
        >
          <textarea
            ref={composer}
            rows={2}
            maxLength={16000}
            aria-label={t('registration.message')}
            value={message}
            placeholder={t('registration.placeholder')}
            onChange={(event) => onMessage(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                send();
              }
            }}
          />
          <div className="registration-send">
            <small>{t('registration.sendHint')}</small>
            {onStop ? (
              <Button
                variant="secondary"
                aria-label={t('registration.stop')}
                disabled={stopping}
                onClick={onStop}
              >
                <Square size={14} fill="currentColor" aria-hidden="true" />
              </Button>
            ) : (
              <Button
                type="submit"
                disabled={busy || !message.trim()}
                aria-label={t('registration.send')}
              >
                <ArrowUp size={17} aria-hidden="true" />
              </Button>
            )}
          </div>
        </form>
      </div>
      {dragging && (
        <div className="registration-drop-overlay" aria-hidden="true">
          <UploadCloud size={30} />
          <span>{t('registration.dropHint')}</span>
        </div>
      )}
    </section>
  );
}
