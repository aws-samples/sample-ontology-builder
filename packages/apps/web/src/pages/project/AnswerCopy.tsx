import { matchQuery, useIsFetching, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Check, Copy } from 'lucide-react';
import { useContext, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { markdownReader, preloadMarkdown } from '../../components/ModelMarkdown';
import { copyBoth } from '../../lib/clipboard';
import { copied } from '../../lib/copied-answer';
import { keys } from '../../lib/query-keys';
import type { Question } from '../../lib/questions';
import { AnswerWordingProject, wordedQuestion } from './AnswerWording';
import { answerTree, hasAnswer, type AnswerParts } from './answer-copy';
import './answer-copy.css';

/**
 * Copies one answer as it is read: its words, its results and what they were counted under
 * (answer-copy). The last thing under every answer, always in sight, so a finger or a Tab
 * finds it as a pointer does.
 */
export function AnswerCopy(answer: AnswerParts) {
  const projectId = useContext(AnswerWordingProject);
  if (!hasAnswer(answer)) return null;
  return projectId ? (
    <TranslatedCopy answer={answer} projectId={projectId} />
  ) : (
    <CopyButton answer={answer} />
  );
}

/** Its cards may show their words in another language than they were written in. */
function TranslatedCopy({ answer, projectId }: { answer: AnswerParts; projectId: string }) {
  const client = useQueryClient();
  const coming = useIsFetching({
    predicate: (query) =>
      answer.exchanges.some(({ question }) =>
        matchQuery({ queryKey: keys.answerWording(projectId, question.id) }, query),
      ),
  });
  return (
    <CopyButton
      answer={answer}
      coming={coming > 0}
      worded={(question) => wordedQuestion(client, projectId, question)}
    />
  );
}

/** Says "copied" once the clipboard has it, and says so when the browser refused. */
function CopyButton({
  answer,
  coming = false,
  worded = (question) => question,
}: {
  answer: AnswerParts;
  /** Its words are still on their way in the reader's language. */
  coming?: boolean;
  worded?: (question: Question) => Question;
}) {
  const { t } = useTranslation('project');
  const [state, setState] = useState<'idle' | 'done' | 'failed'>('idle');
  useEffect(() => {
    if (state === 'idle') return;
    const back = setTimeout(() => setState('idle'), state === 'done' ? 2000 : 6000);
    return () => clearTimeout(back);
  }, [state]);
  const write = async () => {
    const make = markdownReader().then((read) => copied(answerTree(answer, worded, read)));
    try {
      await copyBoth(make);
      setState('done');
    } catch {
      setState('failed');
    }
  };
  const Icon = state === 'done' ? Check : state === 'failed' ? AlertTriangle : Copy;
  return (
    <span className="answer-copy">
      <button
        type="button"
        data-state={state}
        disabled={coming}
        onPointerEnter={preloadMarkdown}
        onFocus={preloadMarkdown}
        onClick={() => void write()}
      >
        <Icon size={14} aria-hidden="true" />
        {state === 'failed' ? (
          <span>{t('answer.copy.failed')}</span>
        ) : (
          // Both labels in one place, as wide as the longer: nothing beside it moves.
          <span className="answer-copy-labels">
            <span aria-hidden={state !== 'idle'}>{t('answer.copy.action')}</span>
            <span aria-hidden={state !== 'done'}>{t('answer.copy.done')}</span>
          </span>
        )}
      </button>
      <span className="visually-hidden" aria-live="polite">
        {state === 'idle' ? '' : t(`answer.copy.${state}`)}
      </span>
    </span>
  );
}
