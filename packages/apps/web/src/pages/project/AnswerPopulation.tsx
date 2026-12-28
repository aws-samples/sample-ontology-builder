import type { TFunction } from 'i18next';
import { Info } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import { relatedRecordsPopulation } from '../../lib/answer-population';
import { shown, type KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer } from '../../lib/questions';
import './answer-population.css';

/** Which records an answer was read from, when records without any are left out of it. */
export function populationText(
  t: TFunction<'project'>,
  answer: Answer,
  snapshot?: KnowledgeSnapshot,
  confirmEmpty = true,
): string | undefined {
  const population = relatedRecordsPopulation(answer);
  if (!population) return undefined;
  const label = (
    reference: { id: string; label: string },
    fallback: 'relatedData' | 'containingData',
  ) => {
    const table = snapshot?.tables.find((item) => item.id === reference.id);
    const readable = (text: string | undefined) => {
      const label = text?.trim() ?? '';
      return /^table_[0-9a-f]{32}$/.test(label) ? '' : label;
    };
    return (
      readable(table && shown(table).label) ||
      readable(reference.label) ||
      t(`answer.population.${fallback}`)
    );
  };
  const confirmedEmpty =
    confirmEmpty &&
    answer.status === 'answered' &&
    outcomeOfAnswer(answer) === 'empty' &&
    !(answer.notes ?? []).some((note) =>
      ['period.no_data', 'period.no_data_before', 'period.covered_until'].includes(note.code),
    );
  return t(confirmedEmpty ? 'answer.population.empty' : 'answer.population.relatedOnly', {
    rowsFrom: label(population.rows_from, 'relatedData'),
    containingRecords: label(population.containing_records, 'containingData'),
  });
}

/** Query population is a scope fact, independent of whether the answer passed review. */
export function AnswerPopulation({
  answer,
  snapshot,
  confirmEmpty = true,
}: {
  answer: Answer;
  snapshot?: KnowledgeSnapshot;
  confirmEmpty?: boolean;
}) {
  const { t } = useTranslation('project');
  const said = populationText(t, answer, snapshot, confirmEmpty);
  if (!said) return null;
  return (
    <div
      className="answer-population"
      role="note"
      aria-label={t('answer.population.label')}
      data-population-kind={answer.read?.population?.kind}
    >
      <Info size={16} aria-hidden="true" />
      <p>{said}</p>
    </div>
  );
}
