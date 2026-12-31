import { locale } from '../i18n';
import { shown, type KnowledgeSnapshot, type Worded } from './knowledge';
import type { Answer } from './questions';
import type { AnswerRead } from './answer-basis';
import type { Note } from './notes';
import { isNoValue, noValueText } from './answer-columns';

// The params of a note (core.query.notes) that name a table, a column, a metric or a
// concept by its label, or a list of them (", ").
const LABEL_PARAMS = new Set([
  'table',
  'tables',
  'column',
  'columns',
  'metric',
  'measure',
  'measures',
  'dimension',
  'concept',
  // A refusal's (core.query.refusals) besides.
  'table_label',
  'column_label',
]);

/** Display copies only: identifiers, filter literals and the saved calculation stay intact. */
export function answerKnowledgeLanguage(
  snapshot: KnowledgeSnapshot | undefined,
  language = locale(),
): KnowledgeSnapshot | undefined {
  if (!snapshot) return undefined;
  const words = <T extends Worded>(item: T): T => ({ ...item, ...shown(item, language) });
  return {
    ...snapshot,
    tables: snapshot.tables.map((table) => ({
      ...words(table),
      columns: table.columns.map(words),
    })),
    metrics: snapshot.metrics.map(words),
    concepts: snapshot.concepts?.map(words),
    concept_relations: snapshot.concept_relations?.map(words),
    relation_types: snapshot.relation_types?.map(words),
  };
}

/** The answer with its columns as a person reads them, where its query named one for itself
 * alone (a SPARQL's variable). The stored answer keeps the names its SQL returns. */
function headed(answer: Answer): Answer {
  const { headings } = answer;
  return headings
    ? { ...answer, columns: answer.columns.map((name) => headings[name] ?? name) }
    : answer;
}

/** Resolve names only against the exact knowledge version which produced the answer. */
export function answerLanguage(
  stored: Answer,
  snapshot: KnowledgeSnapshot | undefined,
  language = locale(),
): Answer {
  const answer = headed(stored);
  if (
    !snapshot ||
    snapshot.version !== answer.knowledge_version ||
    (answer.read && answer.read.knowledge_version !== snapshot.version)
  )
    return answer;
  const table = (id: string) => snapshot.tables.find((item) => item.id === id);
  const column = (tableId: string, name: string) =>
    table(tableId)?.columns.find((item) => item.name === name);
  const label = (item: Worded | undefined, fallback: string) =>
    item ? shown(item, language).label || fallback : fallback;
  const namedTable = <T extends { id: string; label: string }>(item: T): T => ({
    ...item,
    label: label(table(item.id), item.label),
  });
  // Custom result titles are not silently replaced by a metric's generic name.
  const namedResult = (original: string, item: Worded | undefined) =>
    item &&
    [item.label, ...Object.values(item.i18n ?? {}).map((form) => form.label)].includes(original)
      ? label(item, original)
      : original;
  const spec = answer.spec && {
    ...answer.spec,
    measures: answer.spec.measures.map((measure) => ({
      ...measure,
      label: namedResult(
        measure.label,
        snapshot.metrics.find((metric) => metric.id === measure.metric),
      ),
    })),
    dimensions: answer.spec.dimensions.map((dimension) => ({
      ...dimension,
      label: namedResult(dimension.label, column(dimension.table, dimension.column ?? '')),
    })),
  };
  const resultLabels = new Map<string, string>();
  answer.spec?.measures.forEach((item, i) => resultLabels.set(item.label, spec!.measures[i].label));
  answer.spec?.dimensions.forEach((item, i) =>
    resultLabels.set(item.label, spec!.dimensions[i].label),
  );
  const counted = (item: AnswerRead['ratios'][number]['numerator']) => {
    const matches = item.tables.flatMap((t) => {
      const found = column(t.id, item.column);
      return found ? [found] : [];
    });
    return {
      ...item,
      column_label: matches.length === 1 ? label(matches[0], item.column_label) : item.column_label,
      tables: item.tables.map(namedTable),
      rows_from: item.rows_from && namedTable(item.rows_from),
    };
  };
  const read = answer.read && {
    ...answer.read,
    tables: answer.read.tables.map(namedTable),
    filters: answer.read.filters.map((filter) => ({
      ...filter,
      column_label: label(column(filter.table, filter.column), filter.column_label),
    })),
    rules:
      answer.read.rules?.map((rule) =>
        rule.how === 'hidden'
          ? rule
          : {
              ...rule,
              table_label: label(table(rule.table), rule.table_label),
              column_label: label(column(rule.table, rule.column), rule.column_label),
            },
      ) ?? answer.read.rules,
    ratios: answer.read.ratios?.map((ratio) => ({
      ...ratio,
      numerator: counted(ratio.numerator),
      denominator: counted(ratio.denominator),
    })),
    population: answer.read.population && {
      ...answer.read.population,
      rows_from: namedTable(answer.read.population.rows_from),
      containing_records: namedTable(answer.read.population.containing_records),
    },
  };
  // Each knowledge label (a table's, a column's, a metric's, a concept's) by the words it
  // is shown in here; a label two items show differently is left as it is.
  const named = new Map<string, Set<string>>();
  const know = (item: Worded | undefined, ...names: (string | undefined)[]) => {
    if (!item) return;
    const said = label(item, '');
    for (const name of names)
      if (name && said) named.set(name, (named.get(name) ?? new Set()).add(said));
  };
  for (const t of snapshot.tables) {
    know(t, t.label, t.name);
    for (const c of t.columns) know(c, c.label);
  }
  for (const m of snapshot.metrics) know(m, m.label);
  for (const c of snapshot.concepts ?? []) know(c, c.label);
  const renamed = (said: string) => {
    const one = (part: string) => {
      const found = named.get(part);
      return found?.size === 1 ? [...found][0] : part;
    };
    return said.split(', ').map(one).join(', ');
  };
  // A note's words that name knowledge (LABEL_PARAMS), in the reader's language: a value,
  // a period or a count is the note's own and stays as written.
  const worded = (note: Note): Note => ({
    ...note,
    params: Object.fromEntries(
      Object.entries(note.params).map(([key, value]) => [
        key,
        typeof value === 'object'
          ? worded(value)
          : typeof value === 'string' && LABEL_PARAMS.has(key)
            ? renamed(value)
            : typeof value === 'string' && isNoValue(value)
              ? noValueText(language)
              : value,
      ]),
    ),
  });
  const refusal = answer.refusal && {
    ...answer.refusal,
    params:
      answer.refusal.params &&
      Object.fromEntries(
        Object.entries(answer.refusal.params).map(([key, value]) => [
          key,
          typeof value === 'string' && LABEL_PARAMS.has(key) ? renamed(value) : value,
        ]),
      ),
  };
  return {
    ...answer,
    spec,
    read,
    ...(answer.refusal !== undefined && { refusal }),
    columns: answer.columns.map((name) => resultLabels.get(name) ?? name),
    notes: answer.notes.map((note) => {
      if (note.code !== 'period.counted_to_data' || typeof note.params.column !== 'string')
        return worded(note);
      // The note names a date field but has no table ID. Only an unambiguous field
      // among the tables actually read may supply its translated name.
      const names = new Set(
        (answer.read?.tables ?? []).flatMap((used) =>
          (table(used.id)?.columns ?? [])
            .filter(
              (field) => field.label === note.params.column || field.name === note.params.column,
            )
            .map((field) => label(field, String(note.params.column))),
        ),
      );
      return names.size === 1
        ? { ...note, params: { ...note.params, column: [...names][0] } }
        : note;
    }),
  };
}
