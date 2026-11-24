import type {
  Change,
  ConceptKnowledge,
  DefinitionDraft,
  MetricFilter,
  MetricKnowledge,
  TableKnowledge,
  TermKnowledge,
} from '../../lib/knowledge';
import { sameName } from './drafted-definitions';
import { draftedTerm } from './knowledge-draft';

// What each edit form means as changes to the draft: only what was changed is sent, and
// a form that changes two kinds of thing (a column's words and its exclusion, a concept's
// names and its merge) is two changes. The forms (KnowledgeEditor, MetricForm) only hold
// what is typed; this is where it becomes a change.

/** A comma-separated list as typed: its words, trimmed, empty ones dropped. */
export const words = (text: string) =>
  text
    .split(',')
    .map((w) => w.trim())
    .filter(Boolean);

/** What a list of words is the same as, for whether it was changed. */
const same = (a: string[], b: string[]) => a.join() === b.join();

export const AGGREGATIONS: MetricKnowledge['aggregation'][] = [
  'sum',
  'count',
  'count_distinct',
  'avg',
  'min',
  'max',
];

export const OPS = ['=', '!=', 'in', 'not in', '>', '>=', '<', '<='];

/** A metric as its form edits it. */
export type MetricDraft = Pick<
  MetricKnowledge,
  'label' | 'description' | 'synonyms' | 'aggregation' | 'target_column' | 'filters' | 'time_column'
>;

/** A table's name and description: only the ones changed go with it. */
export function tableUpdate(
  table: TableKnowledge,
  edited: { label: string; description: string },
): Change {
  return {
    kind: 'table.update',
    table: table.id,
    ...(edited.label !== table.label && { label: edited.label }),
    ...(edited.description !== table.description && { description: edited.description }),
  };
}

/**
 * A column's words, and which value leaves its rows out: a change for each that was
 * changed (none when nothing was). The exclusion cleared is a null value.
 */
export function columnChanges(
  table: TableKnowledge,
  column: string,
  edited: { label: string; description: string; synonyms: string; exclusion: string },
): Change[] {
  const current = table.columns.find((c) => c.name === column)!;
  const synonymList = words(edited.synonyms);
  const out: Change[] = [];
  const changed =
    edited.label !== current.label ||
    edited.description !== current.description ||
    !same(synonymList, current.synonyms);
  if (changed) {
    out.push({
      kind: 'column.update',
      table: table.id,
      column,
      ...(edited.label !== current.label && { label: edited.label }),
      ...(edited.description !== current.description && { description: edited.description }),
      ...(!same(synonymList, current.synonyms) && { synonyms: synonymList }),
    });
  }
  if ((edited.exclusion || null) !== (current.excludes_rows_when ?? null)) {
    out.push({
      kind: 'exclusion.set',
      table: table.id,
      column,
      value: edited.exclusion || null,
    });
  }
  return out;
}

/**
 * The values to pick from for leaving rows out: the ones the analysis saw, and a value
 * set before by hand that it has not seen, first.
 */
export function exclusionChoices(value: string, values: string[]): string[] {
  return value && !values.includes(value) ? [value, ...values] : values;
}

/** The metric a form holds: no target column counts rows, no time column is none. */
export function metricOfForm(form: {
  label: string;
  description: string;
  synonyms: string;
  aggregation: MetricKnowledge['aggregation'];
  target: string;
  filters: MetricFilter[];
  time: string;
}): MetricDraft {
  return {
    label: form.label,
    description: form.description,
    synonyms: words(form.synonyms),
    aggregation: form.aggregation,
    target_column: form.target || null,
    filters: form.filters,
    time_column: form.time || null,
  };
}

/** A condition's value as typed: a list for `in` and `not in`, else the text. */
export const filterValue = (op: string, text: string): string | string[] =>
  op.includes('in') ? words(text) : text;

/** A new condition: on the table's first column, equal to nothing yet. */
export const blankFilter = (table: TableKnowledge): MetricFilter => ({
  column: table.columns[0]?.name ?? '',
  op: '=',
  value: '',
});

/**
 * A metric edited: every field goes with it, and a target or time column taken away is
 * said to be cleared.
 */
export function metricUpdate(metric: string, edited: MetricDraft): Change {
  return {
    kind: 'metric.update',
    metric,
    label: edited.label,
    description: edited.description,
    synonyms: edited.synonyms,
    aggregation: edited.aggregation,
    filters: edited.filters,
    ...(edited.target_column ? { target_column: edited.target_column } : { clear_target: true }),
    ...(edited.time_column ? { time_column: edited.time_column } : { clear_time: true }),
  };
}

/** A metric to be added to a table: a count, over time when the table has a time column. */
export function blankMetric(table: TableKnowledge): MetricDraft {
  return {
    label: '',
    description: '',
    synonyms: [],
    aggregation: 'count',
    target_column: null,
    filters: [],
    time_column: table.columns.find((c) => c.role === 'time')?.name ?? null,
  };
}

/** A metric added by a person: named for the moment it was added (`now`, in ms). */
export function metricAdd(table: TableKnowledge, metric: MetricDraft, now: number): Change {
  return {
    kind: 'metric.add',
    table: table.id,
    name: `user_${now.toString(36)}`,
    definition: metric,
  };
}

/** A concept defined in words, as confirmed: a term holding its structure, its refers the
 * draft's (the knowledge makes them again from the structure, concept_definitions). One
 * defined again (`before`, the term it replaces) keeps what the sentence does not say of
 * it: its forms in other languages (settled again when published, forms.settled), the
 * meaning it is linked to, its default scope or filter. */
export function definitionAdd(
  draft: DefinitionDraft,
  edited: { name: string; synonyms: string },
  now: Date,
  before?: TermKnowledge,
): Change {
  return {
    kind: 'term.add',
    term: {
      ...before,
      term: edited.name.trim(),
      meaning: draft.meaning,
      synonyms: words(edited.synonyms),
      refers: draft.refers,
      structure: draft.structure,
      source: '',
      added_by: '',
      added_at: now.toISOString(),
    },
  };
}

/**
 * The term `name` said a kind of `other` as well (an inference confirmed), on its latest
 * version: the one defined again in the draft, not applied yet (`index`: replaced in its
 * place, never followed by a second of it that would undo it), else the one kept (`index`
 * null: added). Null when it is no defined concept.
 */
export function kindOfChange(
  changes: Change[],
  kept: TermKnowledge[],
  name: string,
  other: string,
): { index: number | null; change: Change } | null {
  const pending = draftedTerm(changes, name);
  const term = pending?.term ?? kept.find((x) => sameName(x.term, name));
  if (!term?.structure) return null;
  return {
    index: pending?.index ?? null,
    change: {
      kind: 'term.add',
      term: {
        ...term,
        structure: {
          ...term.structure,
          broader: [...new Set([...(term.structure.broader ?? []), other])],
        },
      },
    },
  };
}

/**
 * A term's meaning and other words as edited, only what was changed (nothing changed, no
 * change). A defined concept's sentence is its structure's: it is defined again, never
 * edited apart (the server refuses a meaning for one, edit.TermUpdate), so of one only the
 * other words are sent.
 */
export function termUpdate(
  term: TermKnowledge,
  edited: { meaning?: string; synonyms: string },
): Change | null {
  const synonyms = words(edited.synonyms);
  const meaning =
    !term.structure && edited.meaning !== undefined && edited.meaning !== term.meaning
      ? edited.meaning
      : undefined;
  const renamed = !same(synonyms, term.synonyms);
  if (meaning === undefined && !renamed) return null;
  return {
    kind: 'term.update',
    term: term.term,
    ...(meaning !== undefined && { meaning }),
    ...(renamed && { synonyms }),
  };
}

/**
 * A concept's name and other names (when either changed), then its merge into another
 * concept (when one was chosen).
 */
export function conceptChanges(
  concept: ConceptKnowledge,
  edited: { label: string; synonyms: string; into: string },
): Change[] {
  const named = words(edited.synonyms);
  const out: Change[] = [];
  if (edited.label !== concept.label || !same(named, concept.synonyms)) {
    out.push({
      kind: 'concept.update',
      concept: concept.name,
      ...(edited.label !== concept.label && { label: edited.label }),
      synonyms: named,
    });
  }
  if (edited.into) out.push({ kind: 'concept.merge', concept: concept.name, into: edited.into });
  return out;
}

/** The columns chosen, with one more ticked or one unticked. */
export const toggleColumn = (columns: string[], name: string) =>
  columns.includes(name) ? columns.filter((n) => n !== name) : [...columns, name];

/** Ties a table's columns to a concept; nothing until a table and a column are chosen. */
export function conceptBind(concept: string, table: string, columns: string[]): Change[] {
  return table && columns.length ? [{ kind: 'concept.bind', concept, table, columns }] : [];
}

/**
 * A new concept's identifier: lower case, a letter first, 2 to 63 characters, not taken;
 * and it must have a name.
 */
export function newConceptCheck(
  name: string,
  label: string,
  concepts: ConceptKnowledge[],
): { taken: boolean; valid: boolean } {
  const taken = concepts.some((c) => c.name === name);
  return { taken, valid: /^[a-z][a-z0-9_]{1,62}$/.test(name) && !taken && label.trim() !== '' };
}

/** A new concept, then the first columns that name it (when chosen). */
export function conceptAdd(edited: {
  name: string;
  label: string;
  synonyms: string;
  table: string;
  columns: string[];
}): Change[] {
  return [
    {
      kind: 'concept.add',
      name: edited.name,
      label: edited.label.trim(),
      synonyms: words(edited.synonyms),
    },
    ...conceptBind(edited.name, edited.table, edited.columns),
  ];
}
