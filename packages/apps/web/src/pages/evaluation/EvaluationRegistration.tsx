import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  importKeys,
  registrationApi,
  type RegistrationDraft,
  type RegistrationSession,
} from '../../lib/evaluation-imports';
import { evaluationKeys } from '../../lib/evaluations';
import { jobError } from '../../lib/jobs';
import { RegistrationConversation } from './RegistrationConversation';
import { RegistrationDrafts } from './RegistrationDrafts';
import { RegistrationFilesDialog } from './RegistrationFilesDialog';
import { RegistrationHistory } from './RegistrationHistory';
import './registration.css';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { liveInterval } from '../../lib/realtime';

export default function EvaluationRegistration({ projectId }: { projectId: string }) {
  const { t } = useTranslation('evaluation');
  const cache = useQueryClient();
  const [sessionId, setSessionId] = useState<string | null>(null);
  const activeSession = useRef<string | null>(null);
  const creating = useRef<Promise<RegistrationSession> | null>(null);
  const [offset, setOffset] = useState(0);
  const [message, setMessage] = useState('');
  const [pendingUser, setPendingUser] = useState<{ text: string; previousAt?: string } | null>(
    null,
  );
  const [live, setLive] = useState('');
  const [phase, setPhase] = useState('');
  const [filesDialog, setFilesDialog] = useState<File[] | null>(null);
  const [opened, setOpened] = useState<string | null>(null);
  const [selected, setSelected] = useState<Map<string, number>>(new Map());
  const [mobilePanel, setMobilePanel] = useState<'conversation' | 'drafts'>('conversation');
  const [editingDraft, setEditingDraft] = useState(false);
  const composer = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const box = composer.current;
    if (box) {
      box.style.height = 'auto';
      box.style.height = `${Math.min(box.scrollHeight, 128)}px`;
    }
  }, [message, mobilePanel]);
  const history = useQuery({
    queryKey: [...importKeys.all(projectId), 'list'],
    queryFn: () => registrationApi.list(projectId),
  });
  const observing = useRealtimeQuery(
    projectId,
    'evaluation_import',
    [...importKeys.session(projectId, sessionId), offset],
    sessionId ?? '',
    !!sessionId,
  );
  const query = useQuery({
    queryKey: [...importKeys.session(projectId, sessionId), offset],
    queryFn: () => registrationApi.get(projectId, sessionId!, offset),
    enabled: !!sessionId,
    refetchInterval: (q) => {
      const running = Boolean(
        q.state.data && ['thinking', 'registering'].includes(q.state.data.status),
      );
      return liveInterval(observing, running, running ? 2500 : false);
    },
  });
  const session = query.data;
  const validSelected = new Map(
    [...selected].filter(([id, revision]) => session?.selectable?.[id] === revision),
  );
  const refresh = async () => {
    await cache.invalidateQueries({ queryKey: importKeys.all(projectId) });
  };
  const ensure = async () => {
    if (activeSession.current) return registrationApi.get(projectId, activeSession.current);
    creating.current ??= registrationApi.create(projectId);
    const made = await creating.current.finally(() => {
      creating.current = null;
    });
    activeSession.current = made.id;
    setSessionId(made.id);
    creating.current = null;
    await refresh();
    return made;
  };
  const speak = async (current: RegistrationSession, text: string, filesOnly = false) => {
    setLive('');
    setPhase(t('registration.preparing'));
    await registrationApi.talk(
      projectId,
      current,
      text,
      (event) => {
        if (event.type === 'text') setLive((old) => (old + (event.text ?? '')).slice(-16000));
        if (event.type === 'started') void refresh();
        if (event.type === 'progress')
          setPhase(
            event.message === 'drafts'
              ? t('registration.preparing')
              : t('registration.reading', { name: event.message ?? '' }),
          );
      },
      t('registration.unreachable'),
      filesOnly,
    );
    if (filesOnly) {
      const finished = await registrationApi.get(projectId, current.id);
      if (finished.total) setMobilePanel('drafts');
    }
  };
  const talk = useMutation({
    mutationFn: async (text: string) => {
      const current = await ensure();
      await speak(current, text);
    },
    onSettled: async () => {
      await refresh();
      setPhase('');
      setLive('');
      setPendingUser(null);
    },
    onError: (_error, text) => setMessage((current) => current || text),
  });
  const upload = useMutation({
    mutationFn: async (files: File[]) => {
      let current = await ensure();
      for (const file of files) {
        setPhase(t('registration.uploading', { name: file.name }));
        current = await registrationApi.upload(projectId, current, file);
      }
      await refresh();
      await speak(current, t('registration.fileRequest'), true);
    },
    onSettled: async () => {
      await refresh();
      setPhase('');
      setLive('');
    },
  });
  const register = useMutation({
    mutationFn: async () =>
      registrationApi.register(projectId, session!, Object.fromEntries(validSelected)),
    onSuccess: async () => {
      setSelected(new Map());
      setOpened(null);
      await cache.invalidateQueries({ queryKey: evaluationKeys.cases(projectId) });
      await refresh();
    },
    onError: refresh,
  });
  const cancel = useMutation({
    mutationFn: () => registrationApi.cancel(projectId, session!),
    onSettled: refresh,
  });
  const busy =
    talk.isPending ||
    upload.isPending ||
    register.isPending ||
    (!!session && ['thinking', 'registering'].includes(session.status));
  const pick = (draft: RegistrationDraft) =>
    setSelected((old) => {
      const next = new Map(old);
      if (next.get(draft.id) === draft.revision) next.delete(draft.id);
      else if (next.size < 100) next.set(draft.id, draft.revision);
      return next;
    });
  const lastUserAt = session?.messages.findLast((item) => item.role === 'user')?.at;
  const send = () => {
    const text = message.trim();
    if (!text || busy) return;
    setPendingUser({ text, previousAt: lastUserAt });
    setMobilePanel('conversation');
    setMessage('');
    talk.mutate(text);
  };
  const focusComposer = () => requestAnimationFrame(() => composer.current?.focus());
  const errors = [query.error, talk.error, upload.error, register.error, cancel.error].filter(
    Boolean,
  );
  return (
    <>
      <section className="evaluation-registration" aria-label={t('registration.title')}>
        <header className="registration-heading">
          <p>{t('registration.intro')}</p>
          <RegistrationHistory
            sessions={history.data?.sessions ?? []}
            current={sessionId}
            busy={busy}
            onPick={(id) => {
              activeSession.current = id;
              setSessionId(id);
              setSelected(new Map());
              setOpened(null);
              setEditingDraft(false);
              setOffset(0);
              setLive('');
              setPendingUser(null);
            }}
          />
        </header>
        {(errors.length > 0 || session?.error || !!session?.warnings?.length) && (
          <div className="registration-notices">
            {!!errors.length && (
              <p className="form-error" role="alert">
                {errors[0]?.message}
              </p>
            )}
            {session?.error && (
              <p className="registration-notice" role="status">
                {jobError(session.error)}
              </p>
            )}
            {!!session?.warnings?.length && (
              <ul className="registration-notice" role="status">
                {session.warnings.map((warning) => (
                  <li key={warning}>{jobError(warning)}</li>
                ))}
              </ul>
            )}
          </div>
        )}
        <div
          className="registration-mobile-tabs"
          role="group"
          aria-label={t('registration.panels')}
        >
          <button
            type="button"
            aria-pressed={mobilePanel === 'conversation'}
            onClick={() => setMobilePanel('conversation')}
          >
            {t('registration.conversationTab')}
          </button>
          <button
            type="button"
            aria-pressed={mobilePanel === 'drafts'}
            onClick={() => setMobilePanel('drafts')}
          >
            {t('registration.drafts')} {session?.total ?? 0}
          </button>
        </div>
        <div className="registration-layout" data-panel={mobilePanel}>
          <RegistrationConversation
            sessionId={sessionId}
            files={session?.files ?? []}
            messages={session?.messages ?? []}
            pending={pendingUser && lastUserAt === pendingUser.previousAt ? pendingUser.text : ''}
            live={live}
            message={message}
            phase={phase}
            busy={busy}
            stopping={cancel.isPending}
            composer={composer}
            onMessage={setMessage}
            onSend={send}
            onAddFiles={() => setFilesDialog([])}
            onDropFiles={setFilesDialog}
            onStop={session?.status === 'thinking' ? () => cancel.mutate() : undefined}
          />
          <RegistrationDrafts
            projectId={projectId}
            session={session}
            opened={opened}
            offset={offset}
            selected={validSelected}
            busy={busy}
            editing={editingDraft}
            onOpen={(id) => {
              setOpened(id);
              if (id) setMobilePanel('drafts');
            }}
            onPick={pick}
            onSelect={setSelected}
            onOffset={setOffset}
            onSaved={refresh}
            onEditing={setEditingDraft}
            onDiscuss={(question) => {
              setMessage(t('registration.discussPrompt', { question }));
              setMobilePanel('conversation');
              focusComposer();
            }}
            onRegister={() => register.mutate()}
          />
        </div>
      </section>
      {filesDialog !== null && (
        <RegistrationFilesDialog
          initialFiles={filesDialog}
          existing={session?.files ?? []}
          busy={busy}
          onClose={() => {
            setFilesDialog(null);
            focusComposer();
          }}
          onPrepare={(files) => {
            setFilesDialog(null);
            setMobilePanel('conversation');
            upload.mutate(files);
            focusComposer();
          }}
        />
      )}
    </>
  );
}
