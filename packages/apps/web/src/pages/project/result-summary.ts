import { relatedRecordsPopulation } from '../../lib/answer-population';
import { outcomeOfAnswer } from '../../lib/answer-quality';
import { shown, tableTitle, type KnowledgeSnapshot } from '../../lib/knowledge';
import { isCondition, type Answer, type Question } from '../../lib/questions';
import { questionLabels } from './question-labels';

export type EmptyResultItem = { question: Question; title: string };

function resultTable(answer: Answer, snapshot?: KnowledgeSnapshot): string | undefined {
  const spec = answer.spec;
  if (!spec) return undefined;
  const measures = spec.measures ?? [];
  if (!measures.length) return spec.records_from?.table ?? spec.dimensions?.[0]?.table;
  const tables = new Set<string>();
  const metrics = new Map((snapshot?.metrics ?? []).map((metric) => [metric.id, metric]));
  const addMetric = (id: string): boolean => {
    const seen = new Set<string>();
    let current: string | null | undefined = id;
    while (current) {
      if (seen.has(current)) return false;
      seen.add(current);
      const metric = metrics.get(current);
      if (!metric || metric.status !== 'valid') return false;
      tables.add(metric.table);
      current = metric.divide_by;
    }
    return true;
  };
  for (const measure of measures) {
    if (measure.derive) return undefined;
    if (measure.metric) {
      if (!addMetric(measure.metric)) return undefined;
    } else if (measure.table && measure.table !== 'over') tables.add(measure.table);
    else return undefined;
    if (measure.divide_by && !addMetric(measure.divide_by)) return undefined;
  }
  return tables.size === 1 ? [...tables][0] : undefined;
}

/** A projected lookup value can precede the records named in the question. */
function namedRowSubject(question: Question, snapshot?: KnowledgeSnapshot): string | undefined {
  const spec = question.answer?.spec;
  const dimensions = spec?.dimensions ?? [];
  const first = dimensions[0]?.table;
  if (!snapshot || !spec || spec.records_from || (spec.measures ?? []).length || !first)
    return undefined;
  const tables = new Set(dimensions.map((dimension) => dimension.table));
  if (tables.size < 2) return undefined;
  // Only reconsider a leading lookup table when all its projected fields are
  // constrained lookup values, not independent output attributes or measures.
  if (
    dimensions
      .filter((dimension) => dimension.table === first)
      .some(
        (dimension) =>
          !spec.filters?.some(
            (filter) =>
              isCondition(filter) &&
              filter.table === first &&
              filter.column === dimension.column &&
              ['=', 'in', 'like'].includes(filter.op),
          ),
      )
  )
    return undefined;
  const read = question.answer?.read?.tables;
  if (read && [...tables].some((id) => !read.some((table) => table.id === id))) return undefined;
  const text = questionLabels(question.question, snapshot);
  const named = snapshot.tables.flatMap((table) => {
    if (table.id === first || !tables.has(table.id)) return [];
    const labels = new Set([shown(table).label.trim(), table.label.trim()]);
    const positions = [...labels].flatMap((label) => {
      if (
        !label ||
        snapshot.tables.some(
          (other) =>
            other.id !== table.id &&
            [shown(other).label.trim(), other.label.trim()].includes(label),
        )
      )
        return [];
      const position = text.indexOf(label);
      return position < 0 ? [] : [position];
    });
    return positions.length ? [{ id: table.id, position: Math.min(...positions) }] : [];
  });
  named.sort((left, right) => left.position - right.position);
  return named.length && (named.length === 1 || named[0].position < named[1].position)
    ? named[0].id
    : undefined;
}

export function resultTitle(question: Question, snapshot?: KnowledgeSnapshot): string {
  const fallback = () => questionLabels(question.question, snapshot);
  const answer = question.answer;
  if (!answer) return fallback();
  const id = namedRowSubject(question, snapshot) ?? resultTable(answer, snapshot);
  if (!id || id === 'over') return fallback();
  const read = answer.read?.tables;
  // A fallback SQL path can read a different table from the original spec.
  if (read && !read.some((table) => table.id === id)) return fallback();
  const table = snapshot?.tables.find((item) => item.id === id);
  if (table) {
    const label = shown(table).label.trim();
    const duplicate =
      label &&
      snapshot?.tables.some(
        (other) => other.id !== table.id && shown(other).label.trim() === label,
      );
    return (label && !duplicate ? label : tableTitle(table)) || fallback();
  }
  return read?.find((item) => item.id === id)?.label?.trim() || fallback();
}

/** Candidates only: request-family selection and rendering stay with the caller. */
export function emptyResultItems(
  questions: Question[],
  snapshot?: KnowledgeSnapshot,
): EmptyResultItem[] {
  return questions.flatMap((question) => {
    const answer = question.answer;
    if (
      question.status !== 'answered' ||
      question.withheld ||
      question.cancel_requested ||
      !answer ||
      answer.status !== 'answered' ||
      !Array.isArray(answer.rows) ||
      answer.rows.length !== 0 ||
      outcomeOfAnswer(answer) !== 'empty' ||
      Boolean(relatedRecordsPopulation(answer)) ||
      (answer.notes ?? []).some((note) =>
        ['period.no_data', 'period.no_data_before', 'period.covered_until'].includes(note.code),
      )
    )
      return [];
    return [{ question, title: resultTitle(question, snapshot) }];
  });
}
