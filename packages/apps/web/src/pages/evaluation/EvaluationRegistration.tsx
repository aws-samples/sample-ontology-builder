import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUp, Check, ChevronRight, FileText, MessageSquare, UploadCloud } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { locale } from '../../i18n';
import {
  importKeys,
  registrationApi,
  type RegistrationDraft,
  type RegistrationSession,
} from '../../lib/evaluation-imports';
import { evaluationKeys } from '../../lib/evaluations';
import { RegistrationDraftDetail } from './RegistrationDraftDetail';
import './registration.css';

export default function EvaluationRegistration({ projectId }: { projectId: string }) {
  const { t } = useTranslation('evaluation');
  const cache = useQueryClient();
  const messageId = useId();
  const [sessionId, setSessionId] = useState<string | null>(null);
  const activeSession = useRef<string | null>(null);
  const creating = useRef<Promise<RegistrationSession> | null>(null);
  const [offset, setOffset] = useState(0);
  const [message, setMessage] = useState('');
  const [live, setLive] = useState('');
  const [phase, setPhase] = useState('');
  const [dragging, setDragging] = useState(false);
  const [opened, setOpened] = useState<string | null>(null);
  const [selected, setSelected] = useState<Map<string, number>>(new Map());
  const [mobilePanel, setMobilePanel] = useState<'conversation' | 'drafts'>('conversation');
  const [editingDraft, setEditingDraft] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const detail = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const history = useQuery({
    queryKey: [...importKeys.all(projectId), 'list'],
    queryFn: () => registrationApi.list(projectId),
  });
  const query = useQuery({
    queryKey: [...importKeys.session(projectId, sessionId), offset],
    queryFn: () => registrationApi.get(projectId, sessionId!, offset),
    enabled: !!sessionId,
    refetchInterval: (q) =>
      q.state.data && ['thinking', 'registering'].includes(q.state.data.status) ? 2500 : false,
  });
  const session = query.data;
  const drafts = session?.drafts ?? [];
  const focus = drafts.find((d) => d.id === opened);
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
    const finished = await registrationApi.get(projectId, current.id);
    if (finished.total) setMobilePanel('drafts');
  };
  const talk = useMutation({
    mutationFn: async (text: string) => {
      const current = await ensure();
      await speak(current, text);
    },
    onSettled: async () => {
      setPhase('');
      setLive('');
      await refresh();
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
      setPhase('');
      setLive('');
      await refresh();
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
  const focusedId = focus?.id;
  useEffect(() => {
    if (focusedId) detail.current?.querySelector<HTMLElement>('h3')?.focus();
  }, [focusedId]);
  const selectedHere = (d: RegistrationDraft) => d.ready && selected.get(d.id) === d.revision;
  const pick = (d: RegistrationDraft) =>
    setSelected((old) => {
      const next = new Map(old);
      if (next.get(d.id) === d.revision) next.delete(d.id);
      else if (next.size < 100) next.set(d.id, d.revision);
      return next;
    });
  const back = () => {
    setOpened(null);
    requestAnimationFrame(() =>
      list.current?.querySelector<HTMLButtonElement>(`[data-draft="${opened}"]`)?.focus(),
    );
  };
  const send = () => {
    const text = message.trim();
    if (!text || busy) return;
    setMessage('');
    talk.mutate(text);
  };
  const errors = [query.error, talk.error, upload.error, register.error, cancel.error].filter(
    Boolean,
  );
  return (
    <section className="evaluation-registration" aria-label={t('registration.title')}>
      <header className="registration-heading">
        <div>
          <h3>{t('registration.title')}</h3>
          <p>{t('registration.intro')}</p>
        </div>
        <label>
          <span className="visually-hidden">{t('registration.history')}</span>
          <select
            value={sessionId ?? ''}
            disabled={busy}
            onChange={(e) => {
              const id = e.target.value || null;
              activeSession.current = id;
              setSessionId(id);
              setSelected(new Map());
              setOpened(null);
              setEditingDraft(false);
              setOffset(0);
              setLive('');
            }}
          >
            <option value="">{t('registration.new')}</option>
            {(history.data?.sessions ?? []).map((s) => (
              <option key={s.id} value={s.id}>
                {s.files[0] || t('registration.fromChat')} ·{' '}
                {new Date(s.created_at).toLocaleDateString(locale())} · {s.total}
              </option>
            ))}
            {sessionId && !history.data?.sessions.some((s) => s.id === sessionId) && (
              <option value={sessionId}>{t('registration.current')}</option>
            )}
          </select>
        </label>
      </header>
      {errors.length > 0 && (
        <p className="form-error" role="alert">
          {errors[0]?.message}
        </p>
      )}
      {session?.error && (
        <p className="registration-notice" role="status">
          {session.error}
        </p>
      )}
      {!!session?.warnings?.length && (
        <ul className="registration-notice" role="status">
          {session.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}
      <div className="registration-mobile-tabs" role="group" aria-label={t('registration.panels')}>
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
        <section className="registration-conversation" aria-label={t('registration.conversation')}>
          <div
            className="registration-drop"
            data-dragging={dragging || undefined}
            data-filled={!!session?.files.length || undefined}
            onDragOver={(e) => {
              e.preventDefault();
              if (!busy) setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              if (!busy && e.dataTransfer.files.length)
                upload.mutate(Array.from(e.dataTransfer.files));
            }}
          >
            <UploadCloud size={28} aria-hidden="true" />
            <strong>{t('registration.drop')}</strong>
            <p>{t('registration.formats')}</p>
            <input
              ref={fileInput}
              type="file"
              multiple
              accept=".xlsx,.csv,.tsv,.pdf,.docx,.txt,.md"
              className="visually-hidden"
              tabIndex={-1}
              aria-label={t('registration.chooseFile')}
              disabled={busy}
              onChange={(e) => {
                if (e.target.files?.length) upload.mutate(Array.from(e.target.files));
                e.target.value = '';
              }}
            />
            <Button variant="secondary" disabled={busy} onClick={() => fileInput.current?.click()}>
              {t('registration.chooseFile')}
            </Button>
          </div>
          {!!session?.files.length && (
            <ul className="registration-files">
              {session.files.map((f) => (
                <li key={f.id}>
                  <FileText size={14} aria-hidden="true" />
                  <span>{f.name}</span>
                  {f.ready && <Check size={14} aria-hidden="true" />}
                </li>
              ))}
            </ul>
          )}
          <div
            className="registration-messages"
            role="region"
            tabIndex={0}
            aria-label={t('registration.messages')}
          >
            {!session?.messages.length && (
              <p className="registration-chat-hint">
                <MessageSquare size={18} aria-hidden="true" />
                {t('registration.chatHint')}
              </p>
            )}
            {session?.messages.map((m, i) => (
              <article key={`${i}:${m.at}`} data-role={m.role}>
                <small>
                  {t(m.role === 'user' ? 'registration.you' : 'registration.assistant')}
                </small>
                <ModelMarkdown text={m.text} />
              </article>
            ))}
            {live && (
              <article data-role="assistant">
                <ModelMarkdown text={live} />
              </article>
            )}
          </div>
          {(busy || phase) && (
            <div className="registration-working" role="status">
              <span className="activity-dot" />
              {phase || t('registration.preparing')}
            </div>
          )}
          <form
            className="registration-composer"
            onSubmit={(e) => {
              e.preventDefault();
              send();
            }}
          >
            <label htmlFor={messageId}>{t('registration.message')}</label>
            <textarea
              id={messageId}
              ref={composer}
              rows={3}
              maxLength={16000}
              value={message}
              placeholder={t('registration.placeholder')}
              onChange={(e) => setMessage(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  send();
                }
              }}
            />
            <div>
              <small>{t('registration.sendHint')}</small>
              <Button
                type="submit"
                disabled={busy || !message.trim()}
                aria-label={t('registration.send')}
              >
                <ArrowUp size={17} />
              </Button>
            </div>
          </form>
          {session?.status === 'thinking' && (
            <button
              type="button"
              className="registration-stop"
              disabled={cancel.isPending}
              onClick={() => cancel.mutate()}
            >
              {t('registration.stop')}
            </button>
          )}
        </section>
        <div className="registration-workbench" ref={detail}>
          <div className="registration-counts">
            <span>
              <strong>{session?.total ?? 0}</strong>
              {t('registration.drafts')}
            </span>
            <span>
              <strong>{session?.ready ?? 0}</strong>
              {t('registration.ready')}
            </span>
            <span>
              <strong>{session?.registered ?? 0}</strong>
              {t('registration.registered')}
            </span>
          </div>
          {focus && session ? (
            <RegistrationDraftDetail
              key={focus.id}
              projectId={projectId}
              session={session}
              draft={focus}
              busy={busy}
              selected={selectedHere(focus)}
              onBack={back}
              onPick={() => pick(focus)}
              onSaved={refresh}
              onEditingChange={setEditingDraft}
              onDiscuss={() => {
                setMessage(t('registration.discussPrompt', { question: focus.reference.question }));
                setMobilePanel('conversation');
                requestAnimationFrame(() => composer.current?.focus());
              }}
            />
          ) : (
            <>
              {drafts.length ? (
                <>
                  <div className="registration-list-actions">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        setSelected(
                          new Map(drafts.filter((d) => d.ready).map((d) => [d.id, d.revision])),
                        )
                      }
                    >
                      {t('registration.selectReady')}
                    </button>
                    <button type="button" onClick={() => setSelected(new Map())}>
                      {t('clear')}
                    </button>
                  </div>
                  <ul className="registration-draft-list" ref={list}>
                    {drafts.map((d) => (
                      <li key={d.id}>
                        <input
                          type="checkbox"
                          aria-label={t('registration.selectQuestion', {
                            question: d.reference.question,
                          })}
                          disabled={!d.ready || busy}
                          checked={selectedHere(d)}
                          onChange={() => pick(d)}
                        />
                        <button type="button" data-draft={d.id} onClick={() => setOpened(d.id)}>
                          <div>
                            <small>
                              {[d.reference.category, d.reference.subcategory]
                                .filter(Boolean)
                                .join(' / ') ||
                                d.reference.source_location ||
                                t('registration.fromChat')}
                            </small>
                            <strong>
                              {d.reference.question ||
                                d.reference.title ||
                                t('registration.untitled')}
                            </strong>
                            <span>
                              {d.reference.checks?.map((c) => t(`types.${c.kind}`)).join(' · ') ||
                                t('registration.expectationMissing')}
                            </span>
                          </div>
                          <em data-ready={d.ready}>
                            {t(
                              d.registered_case_id
                                ? 'registration.registered'
                                : d.ready
                                  ? 'registration.ready'
                                  : 'registration.needs',
                            )}
                          </em>
                          <ChevronRight size={17} aria-hidden="true" />
                        </button>
                      </li>
                    ))}
                  </ul>
                </>
              ) : (
                <div className="registration-empty">
                  <FileText size={34} aria-hidden="true" />
                  <h4>{t('registration.emptyTitle')}</h4>
                  <p>{t('registration.emptyHint')}</p>
                </div>
              )}
              {(offset > 0 || session?.next != null) && (
                <nav className="decision-pages" aria-label={t('registration.pages')}>
                  <button
                    type="button"
                    disabled={offset === 0}
                    onClick={() => setOffset((o) => Math.max(0, o - 25))}
                  >
                    {t('previous')}
                  </button>
                  <span>
                    {offset + 1}–{offset + drafts.length} / {session?.total}
                  </span>
                  <button
                    type="button"
                    disabled={session?.next == null}
                    onClick={() => setOffset(session!.next!)}
                  >
                    {t('next')}
                  </button>
                </nav>
              )}
            </>
          )}
        </div>
      </div>
      {!editingDraft && (
        <footer className="registration-footer">
          <span>{t('registration.selected', { count: validSelected.size })}</span>
          <p>{t('registration.notPublished')}</p>
          <Button
            disabled={busy || validSelected.size === 0 || !session}
            onClick={() => register.mutate()}
          >
            {t('registration.register', { count: validSelected.size })}
          </Button>
        </footer>
      )}
    </section>
  );
}
