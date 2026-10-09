import { ChevronRight, FileText, ListChecks } from 'lucide-react';
import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import type { RegistrationDraft, RegistrationSession } from '../../lib/evaluation-imports';
import { RegistrationDraftDetail } from './RegistrationDraftDetail';

export function RegistrationDrafts({
  projectId,
  session,
  opened,
  offset,
  selected,
  busy,
  editing,
  onOpen,
  onPick,
  onSelect,
  onOffset,
  onSaved,
  onEditing,
  onDiscuss,
  onRegister,
}: {
  projectId: string;
  session?: RegistrationSession;
  opened: string | null;
  offset: number;
  selected: Map<string, number>;
  busy: boolean;
  editing: boolean;
  onOpen: (id: string | null) => void;
  onPick: (draft: RegistrationDraft) => void;
  onSelect: (selection: Map<string, number>) => void;
  onOffset: (offset: number) => void;
  onSaved: () => Promise<void>;
  onEditing: (editing: boolean) => void;
  onDiscuss: (question: string) => void;
  onRegister: () => void;
}) {
  const { t } = useTranslation('evaluation');
  const body = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const drafts = session?.drafts ?? [];
  const focus = drafts.find((draft) => draft.id === opened);
  const focusedId = focus?.id;
  useEffect(() => {
    if (body.current) body.current.scrollTop = 0;
    if (focusedId) body.current?.querySelector<HTMLElement>('h3')?.focus();
  }, [focusedId, offset]);
  const back = () => {
    onEditing(false);
    onOpen(null);
    requestAnimationFrame(() =>
      list.current?.querySelector<HTMLButtonElement>(`[data-draft="${opened}"]`)?.focus(),
    );
  };
  const picked = (draft: RegistrationDraft) =>
    draft.ready && selected.get(draft.id) === draft.revision;
  return (
    <section className="registration-workbench" aria-label={t('registration.draftsTitle')}>
      <header className="registration-pane-header registration-draft-heading">
        <h3>
          <ListChecks size={18} aria-hidden="true" />
          {t('registration.draftsTitle')}
          {!!session?.total && <span>{session.total}</span>}
        </h3>
        {!!session?.total && (
          <div className="registration-counts">
            <span>
              {t('registration.ready')} <strong>{session.ready}</strong>
            </span>
            <span>
              {t('registration.registered')} <strong>{session.registered}</strong>
            </span>
          </div>
        )}
      </header>
      {!focus && !!drafts.length && (
        <div className="registration-list-actions">
          <span>{t('registration.reviewHint')}</span>
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              onSelect(
                new Map(
                  drafts.filter((draft) => draft.ready).map((draft) => [draft.id, draft.revision]),
                ),
              )
            }
          >
            {t('registration.selectReady')}
          </button>
        </div>
      )}
      <div
        className="registration-draft-body"
        ref={body}
        role="region"
        aria-label={t('registration.drafts')}
        tabIndex={0}
      >
        {focus && session ? (
          <RegistrationDraftDetail
            key={focus.id}
            projectId={projectId}
            session={session}
            draft={focus}
            busy={busy}
            selected={picked(focus)}
            onBack={back}
            onPick={() => onPick(focus)}
            onSaved={onSaved}
            onEditingChange={onEditing}
            onDiscuss={() => onDiscuss(focus.reference.question)}
          />
        ) : drafts.length ? (
          <ul className="registration-draft-list" ref={list}>
            {drafts.map((draft) => (
              <li key={draft.id}>
                <input
                  type="checkbox"
                  aria-label={t('registration.selectQuestion', {
                    question: draft.reference.question,
                  })}
                  disabled={!draft.ready || busy}
                  checked={picked(draft)}
                  onChange={() => onPick(draft)}
                />
                <button type="button" data-draft={draft.id} onClick={() => onOpen(draft.id)}>
                  <div>
                    <small>
                      {[draft.reference.category, draft.reference.subcategory]
                        .filter(Boolean)
                        .join(' / ') ||
                        draft.reference.source_location ||
                        t('registration.fromChat')}
                    </small>
                    <strong>
                      {draft.reference.question ||
                        draft.reference.title ||
                        t('registration.untitled')}
                    </strong>
                    <span>
                      {draft.reference.checks
                        ?.map((check) => t(`types.${check.kind}`))
                        .join(' · ') || t('registration.expectationMissing')}
                    </span>
                  </div>
                  <em data-ready={draft.ready}>
                    {t(
                      draft.registered_case_id
                        ? 'registration.registered'
                        : draft.ready
                          ? 'registration.ready'
                          : 'registration.needs',
                    )}
                  </em>
                  <ChevronRight size={17} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <div className="registration-empty">
            <FileText size={34} aria-hidden="true" />
            <h4>{t('registration.emptyTitle')}</h4>
            <p>{t('registration.emptyHint')}</p>
          </div>
        )}
      </div>
      {!focus && (offset > 0 || session?.next != null) && (
        <nav className="decision-pages" aria-label={t('registration.pages')}>
          <button
            type="button"
            disabled={offset === 0}
            onClick={() => onOffset(Math.max(0, offset - 25))}
          >
            {t('previous')}
          </button>
          <span>
            {offset + 1}–{offset + drafts.length} / {session?.total}
          </span>
          <button
            type="button"
            disabled={session?.next == null}
            onClick={() => onOffset(session!.next!)}
          >
            {t('next')}
          </button>
        </nav>
      )}
      {!editing && selected.size > 0 && (
        <footer className="registration-footer">
          <div>
            <strong>{t('registration.selected', { count: selected.size })}</strong>
            <button type="button" onClick={() => onSelect(new Map())}>
              {t('clear')}
            </button>
            <p>{t('registration.notPublished')}</p>
          </div>
          <Button disabled={busy || !session} onClick={onRegister}>
            {t('registration.register', { count: selected.size })}
          </Button>
        </footer>
      )}
    </section>
  );
}
