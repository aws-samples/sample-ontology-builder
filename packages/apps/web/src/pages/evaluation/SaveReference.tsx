import { BookmarkPlus } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import type { ReferenceInput } from '../../lib/evaluations';
import type { Question } from '../../lib/questions';
import { questionsApi } from '../../lib/questions';
import { keys } from '../../lib/query-keys';
import { LoadError } from '../../components/LoadError';
import { answerTables } from '../../lib/answer-basis';
import { newCheck, ReferenceEditor } from './ReferenceEditor';

export function SaveReference({
  projectId,
  question,
  seed: given,
  label,
}: {
  projectId: string;
  question: Question;
  /** What this answer seeds beyond its question (a document answer's source and checks). */
  seed?: Partial<ReferenceInput>;
  label?: string;
}) {
  const { t } = useTranslation('evaluation');
  const [open, setOpen] = useState(false);
  const context = useQuery({
    queryKey: keys.questionOptions(projectId),
    queryFn: () => questionsApi.options(projectId),
    enabled: open,
  });
  const answer = question.answer;
  const asked = new Date(question.asked_at);
  const asOf =
    Number.isNaN(asked.valueOf()) || !context.data?.time_zone
      ? undefined
      : new Intl.DateTimeFormat('en-CA', {
          timeZone: context.data.time_zone,
          year: 'numeric',
          month: '2-digit',
          day: '2-digit',
        }).format(asked);
  const status = ['answered', 'needs_clarification', 'not_answerable', 'split'].includes(
    question.status,
  )
    ? question.status
    : 'answered';
  const seed: Partial<ReferenceInput> = {
    question: question.question,
    origin_question: question.id,
    reference_source: 'existing_answer',
    as_of: asOf,
    tables: answer ? answerTables(answer) : [],
    observed_sql: answer?.sql && answer.sql.length <= 16000 ? answer.sql : '',
    checks: [{ ...newCheck('status'), value: status }],
    ...given,
  };
  return (
    <>
      <button
        type="button"
        className="answer-save-reference"
        title={t('saveFromAnswer')}
        aria-label={label ? t('saveAction') : undefined}
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        <BookmarkPlus size={13} aria-hidden="true" />
        <span>{label ?? t('saveAction')}</span>
      </button>
      <Dialog
        open={open}
        title={t('saveFromAnswer')}
        onClose={() => setOpen(false)}
        className="evaluation-dialog"
      >
        {open && (
          <div className="evaluation-workspace">
            {context.isError ? (
              <LoadError error={context.error} onRetry={() => void context.refetch()} />
            ) : context.isPending ? (
              <p role="status">{t('starting')}</p>
            ) : (
              <ReferenceEditor
                projectId={projectId}
                seed={seed}
                draftId={`question:${question.id}`}
                onCancel={() => setOpen(false)}
                onSaved={() => setOpen(false)}
              />
            )}
          </div>
        )}
      </Dialog>
    </>
  );
}
