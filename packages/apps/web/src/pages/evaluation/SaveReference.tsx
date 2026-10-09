import { ListChecks } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Dialog } from '../../components/Dialog';
import type { ReferenceInput } from '../../lib/evaluations';
import type { Question } from '../../lib/questions';
import { answerTables } from '../../lib/answer-basis';
import { newCheck, ReferenceEditor } from './ReferenceEditor';

export function SaveReference({ projectId, question }: { projectId: string; question: Question }) {
  const { t } = useTranslation('evaluation');
  const [open, setOpen] = useState(false);
  const answer = question.answer;
  const asked = new Date(question.asked_at);
  const asOf = Number.isNaN(asked.valueOf())
    ? undefined
    : new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Asia/Seoul',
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
    title: question.question.slice(0, 160),
    question: question.question,
    origin_question: question.id,
    reference_source: 'existing_answer',
    as_of: asOf,
    tables: answer ? answerTables(answer) : [],
    checks: [
      { ...newCheck('status'), value: status },
      ...(answer?.sql ? [{ ...newCheck('sql_result'), value: answer.sql }] : []),
    ],
  };
  return (
    <>
      <button type="button" className="answer-open-desk" onClick={() => setOpen(true)}>
        <ListChecks size={13} />
        {t('saveFromAnswer')}
      </button>
      <Dialog
        open={open}
        title={t('saveFromAnswer')}
        onClose={() => setOpen(false)}
        className="evaluation-dialog"
      >
        {open && (
          <div className="evaluation-workspace">
            <ReferenceEditor
              projectId={projectId}
              seed={seed}
              onCancel={() => setOpen(false)}
              onSaved={() => setOpen(false)}
            />
          </div>
        )}
      </Dialog>
    </>
  );
}
