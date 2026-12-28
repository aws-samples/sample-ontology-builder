import i18n from '../i18n';
import {
  columnName,
  describeChange,
  describeMetric,
  shown,
  shownAliases,
  shownLabel,
  tableTitle,
  type Change,
  type KnowledgeSnapshot,
  type MetricKnowledge,
} from './knowledge';

/** A prepared change as a person compares it: what the knowledge says now, and what it says
 * once the change is taken. */
export type ChangeSides = {
  /** The word, metric, column or table it is about; empty when `then` says it. */
  about: string;
  /** Empty: the knowledge says nothing about it yet. Null: only `then` tells it. */
  now: string | null;
  then: string;
};

const said = (...parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(' · ');

/** What `change` replaces beside what it puts there, in the reader's words. */
export function changeSides(change: Change, snapshot: KnowledgeSnapshot): ChangeSides {
  const t = i18n.t.bind(i18n);
  const removed = t('review:sides.removed');
  const alsoCalled = (names: string[]) =>
    t('review:sides.names', { list: names.join(', ') || t('knowledge:change.none') });
  const only = (): ChangeSides => ({
    about: '',
    now: null,
    then: describeChange(change, snapshot),
  });
  const tableOf = (id: string) => snapshot.tables.find((table) => table.id === id);
  /** A metric's calculation, with its period when the change moves it. */
  const calculation = (metric: MetricKnowledge, period: boolean) => {
    const table = tableOf(metric.table);
    return said(
      describeMetric(metric, table, snapshot.metrics),
      period &&
        metric.time_column &&
        t('review:sides.period', { column: columnName(table, metric.time_column) }),
    );
  };
  switch (change.kind) {
    case 'term.add':
    case 'term.update':
    case 'term.remove': {
      const word = change.kind === 'term.add' ? change.term.term : change.term;
      const kept = (snapshot.terms ?? []).find(
        (term) => term.term.toLowerCase() === word.toLowerCase(),
      );
      const given = change.kind === 'term.add' ? change.term : change;
      const names = 'synonyms' in given ? given.synonyms : undefined;
      const meaning = 'meaning' in given ? given.meaning : undefined;
      return {
        about: word,
        now: kept
          ? said(kept.meaning, names && kept.synonyms.length > 0 && alsoCalled(kept.synonyms))
          : '',
        then:
          change.kind === 'term.remove'
            ? removed
            : said(meaning ?? kept?.meaning, !!names?.length && alsoCalled(names)) ||
              describeChange(change, snapshot),
      };
    }
    case 'metric.update':
    case 'metric.remove':
    case 'proposal.accept': {
      const metric = snapshot.metrics.find((found) => found.id === change.metric);
      if (!metric) return only();
      const about = shownLabel(metric, metric.name);
      if (change.kind === 'metric.remove')
        return { about, now: calculation(metric, false), then: removed };
      const next: MetricKnowledge =
        change.kind === 'proposal.accept'
          ? { ...metric, ...metric.proposed }
          : {
              ...metric,
              aggregation: change.aggregation ?? metric.aggregation,
              target_column: change.clear_target
                ? null
                : (change.target_column ?? metric.target_column),
              filters: change.filters ?? metric.filters,
              time_column: change.clear_time ? null : (change.time_column ?? metric.time_column),
              divide_by: change.clear_divide_by ? null : (change.divide_by ?? metric.divide_by),
            };
      const period = next.time_column !== metric.time_column;
      const now = calculation(metric, period);
      const then = calculation(next, period);
      const words = change.kind === 'metric.update' ? change : null;
      const names = (list: string[] = []) =>
        words?.synonyms ? alsoCalled(shownAliases(metric, list)) : '';
      if (now !== then)
        return {
          about,
          now: said(now, words?.description && metric.description, names(metric.synonyms)),
          then: said(
            then,
            words?.label &&
              words.label !== metric.label &&
              t('review:sides.name', { label: words.label }),
            words?.description,
            names(words?.synonyms),
          ),
        };
      if (!words) return only();
      // Only its words move: they are the two sides, not a calculation that stays.
      return {
        about,
        now: said(
          words.label && about,
          words.description && metric.description,
          names(metric.synonyms),
        ),
        then:
          said(words.label, words.description, names(words.synonyms)) ||
          describeChange(change, snapshot),
      };
    }
    case 'concept.update': {
      const concept = snapshot.concepts?.find((found) => found.name === change.concept);
      if (!concept) return only();
      const { label, synonyms } = change;
      return {
        about: shownLabel(concept, concept.name),
        now: said(
          label && shownLabel(concept, concept.name),
          synonyms && alsoCalled(shown(concept).synonyms),
        ),
        then: said(label, synonyms && alsoCalled(synonyms)) || describeChange(change, snapshot),
      };
    }
    case 'metric.add': {
      const { definition } = change;
      const table = tableOf(change.table);
      return {
        about: said(definition.label, table && tableTitle(table)),
        now: '',
        then: said(
          describeMetric(
            {
              ...definition,
              id: '',
              name: change.name,
              description: '',
              synonyms: [],
              table: change.table,
              target_column: definition.target_column ?? null,
              filters: definition.filters ?? [],
              time_column: definition.time_column ?? null,
              unknowns: [],
              status: 'valid',
              problems: [],
              proposed: null,
            },
            table,
            snapshot.metrics,
          ),
          definition.description,
        ),
      };
    }
    case 'table.update': {
      const table = tableOf(change.table);
      if (!table) return only();
      return {
        about: tableTitle(table),
        now: said(change.label && tableTitle(table), change.description && table.description),
        then: said(change.label, change.description) || describeChange(change, snapshot),
      };
    }
    case 'column.update': {
      const table = tableOf(change.table);
      const column = table?.columns.find((found) => found.name === change.column);
      const words = said(change.label, change.description);
      const more =
        change.synonyms ??
        change.value_decision ??
        change.no_value_marker ??
        change.declined_no_value_marker;
      if (!table || !column || !words || more !== undefined) return only();
      return {
        about: `${tableTitle(table)} · ${shownLabel(column, column.name)}`,
        now: said(change.label && shownLabel(column, ''), change.description && column.description),
        then: words,
      };
    }
    case 'exclusion.set': {
      const table = tableOf(change.table);
      const column = table?.columns.find((found) => found.name === change.column);
      if (!table || !column) return only();
      const rule = (value: string | null | undefined) =>
        value
          ? t('review:sides.leftOut', { column: shownLabel(column, column.name), value })
          : t('review:sides.allCounted');
      return {
        about: tableTitle(table),
        now: rule(column.excludes_rows_when),
        then: said(
          rule(change.value),
          change.value && change.scope && t(`knowledge:scope.${change.scope}`),
        ),
      };
    }
    case 'row_identity.add': {
      const table = tableOf(change.table);
      if (!table) return only();
      const named = (name: string) =>
        shownLabel(table.columns.find((found) => found.name === name) ?? {}, name);
      return {
        about: tableTitle(table),
        now: null,
        then: t('review:sides.identity', {
          column: named(change.column),
          marker: change.marker,
          instead: named(change.instead),
        }),
      };
    }
    default:
      return only();
  }
}
