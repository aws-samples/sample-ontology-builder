import type { Language } from '../../i18n';
import { answerColumns, cellText, type ColumnFormat } from '../../lib/answer-columns';
import { answerKnowledgeLanguage, answerLanguage } from '../../lib/answer-language';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import { answerTrend } from '../../lib/answer-trend';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Answer, Question } from '../../lib/questions';
import { resultForm } from './result-form';

/** A result as a table is drawn: its columns' names, and each cell as it is written there.
 * `place`: its number among the results of a report. */
export type DrawnTable = { columns: string[]; rows: string[][]; place?: string };

/** Which columns are written with every digit (`full`), whatever scale the reader asked for. */
export const exactColumns = (formats: ColumnFormat[], full: boolean, respectPrecision?: boolean) =>
  formats.map((format) => full && (!respectPrecision || format.decimals == null));

/** Rows few enough that the table is the answer even under a chart. */
const SMALL_TABLE_ROWS = 12;

/** Whether a card opens on its table: always with no chart over it, else where the table is
 * short, or holds measures the chart does not draw. */
export const opensOnTable = (answer: Answer, formats: ColumnFormat[], chart: boolean) =>
  !chart ||
  answer.rows.length <= SMALL_TABLE_ROWS ||
  formats.filter((f) => f.kind === 'measure').length > 1;

/** What a result's card draws as a table (AnswerCard, CalculationResult), in the reader's
 * language; null where it draws figures, words or a chart alone. */
export function cardTable(
  { answer: recorded, status, withheld }: Question,
  knowledge: KnowledgeSnapshot | undefined,
  language: Language,
): DrawnTable | null {
  if (!recorded || withheld || status !== 'answered' || outcomeOfAnswer(recorded) !== 'answered')
    return null;
  const answer = answerLanguage(recorded, knowledge, language);
  const formats = answerColumns(answer, answerKnowledgeLanguage(knowledge, language));
  const measureAt = formats.findIndex((f) => f.kind === 'measure');
  if (
    resultForm(answer, formats) !== 'rows' ||
    !opensOnTable(answer, formats, Boolean(answerTrend(answer, formats, measureAt)))
  )
    return null;
  return {
    columns: answer.columns,
    rows: answer.rows.map((row) => row.map((value, i) => cellText(value, formats[i]))),
  };
}
