import { ArrowRight, ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import i18n, { locale } from '../../i18n';
import { fullKo } from '../../lib/format';
import {
  shown,
  shownLabel,
  definitionParent,
  formWords,
  columnName,
  describeMetric,
  proposalsOf,
  tableTitle,
  type KnowledgeSnapshot,
  type TableKnowledge,
  type TermKnowledge,
} from '../../lib/knowledge';
import { LANES, laneOf } from '../../lib/knowledge-map';
import { CodeValues, Coverage, Filter, matches } from './inspector-parts';
import { LIST_TITLE, type Focus, type KnowledgeScope, type ListKind } from './knowledge-focus';
import { ConceptAddButton, TermEdit } from './KnowledgeEditor';
import { ConceptDefineButton } from './ConceptDefine';
import { DefinitionTree } from './DefinitionTree';
import { MeaningLinkButton, MeaningList } from './MeaningLink';
import { JoinAddButton } from './JoinAdd';
import { ReviewLauncher } from './ReviewLauncher';

export type Go = (focus: Focus, replace?: boolean) => void;

export function listCount(list: ListKind, scope: KnowledgeScope): number {
  switch (list) {
    case 'project':
      return scope.projectList?.total ?? 0;
    case 'concepts':
      // A concept a person defined (a term) is one of the project's concepts too.
      return (
        (scope.projectGraph?.counts.concept ??
          scope.concepts.concepts.filter((c) => !c.projectNode || c.projectNode.kind === 'concept')
            .length) + (scope.snapshot.terms?.length ?? 0)
      );
    case 'tables':
      return scope.tables.length;
    case 'joins':
      return scope.joins.length;
    case 'metrics':
      return scope.metrics.filter((m) => m.status === 'valid').length;
    case 'codes':
      return codeDomains(scope).length;
    case 'proposals':
      // What the analysis proposes and what people's changes wait for: one count everywhere.
      return (
        proposalsOf(scope.tables, scope.metrics, scope.snapshot.definition_pairs).length +
        scope.pending.length
      );
    case 'reviews':
      return conceptsToReview(scope).length;
  }
}

function codeDomains(scope: KnowledgeScope) {
  const ids = new Set(scope.tables.map((t) => t.id));
  return scope.snapshot.code_domains.filter((d) => ids.has(d.table));
}

/** Concepts a person should look at: what the checks doubted, and what nothing connects. */
export function conceptsToReview(scope: KnowledgeScope) {
  return scope.concepts.concepts
    .map((info) => {
      const misaligned = info.bindings.filter((b) => !b.aligned).length;
      return {
        info,
        reasons: [
          ...info.concept.problems,
          ...(misaligned ? [i18n.t('knowledge:lists.misaligned', { count: misaligned })] : []),
        ],
      };
    })
    .filter((r) => r.reasons.length);
}

const SEARCHABLE = ['concepts', 'tables', 'joins', 'metrics', 'codes'] as const;
const searchable = (list: ListKind): list is (typeof SEARCHABLE)[number] =>
  (SEARCHABLE as readonly string[]).includes(list);

/** Everything of one kind the knowledge holds; an item opens where it lives. */
export function KnowledgeList({
  list,
  words = '',
  scope,
  onFocus,
}: {
  list: ListKind;
  /** What the list is filtered by; kept with the step, so going back finds it again. */
  words?: string;
  scope: KnowledgeScope;
  onFocus: Go;
}) {
  const { t } = useTranslation('knowledge');
  const setWords = (next: string) => onFocus({ kind: 'list', list, words: next }, true);
  const tables = new Map(scope.snapshot.tables.map((t) => [t.id, t]));
  const placeholder = searchable(list) ? t(`lists.placeholder.${list}`) : undefined;
  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind">{t('lists.kind')}</p>
        <h3>
          {LIST_TITLE[list]} <span className="inspector-count">{listCount(list, scope)}</span>
        </h3>
      </header>
      {placeholder && <Filter value={words} placeholder={placeholder} onChange={setWords} />}
      {list === 'concepts' && (
        <div className="item-list-tools">
          <ConceptDefineButton
            snapshot={scope.snapshot}
            taken={(scope.snapshot.terms ?? []).map((x) => x.term)}
          />
          <ConceptAddButton concepts={scope.snapshot.concepts ?? []} tables={scope.tables} />
        </div>
      )}
      {list === 'reviews' && (
        <>
          <p className="inspector-note">{t('lists.reviewNote')}</p>
          <ul className="item-list">
            {conceptsToReview(scope).map(({ info, reasons }) => (
              <li key={info.concept.name} className="item proposal">
                <button
                  type="button"
                  className="item-head"
                  onClick={() => onFocus({ kind: 'concept', id: info.concept.name })}
                >
                  <span>
                    <strong>{shownLabel(info.concept, info.concept.name)}</strong>
                    <small>
                      {t('lists.counts', {
                        tables: info.tables.length,
                        metrics: info.metrics.length,
                      })}
                    </small>
                  </span>
                  <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
                </button>
                <ul className="concept-problems review-reasons">
                  {reasons.map((r) => (
                    <li key={r}>{r}</li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </>
      )}
      {list === 'concepts' && (
        <ul className="item-list">
          {[...scope.concepts.concepts]
            .sort((a, b) => b.tables.length - a.tables.length)
            .filter((c) =>
              matches(
                words,
                c.concept.label,
                c.concept.name,
                ...c.concept.synonyms,
                ...formWords(c.concept),
              ),
            )
            .map((c) => (
              <li key={c.concept.name} className="item">
                <button
                  type="button"
                  className="item-head"
                  onClick={() => onFocus({ kind: 'concept', id: c.concept.name })}
                >
                  <span>
                    <strong>{shownLabel(c.concept, c.concept.name)}</strong>
                    <small>
                      {t('lists.counts', { tables: c.tables.length, metrics: c.metrics.length })}
                      {c.terms.length > 0 && t('lists.learnedTerms', { count: c.terms.length })}
                    </small>
                    {shown(c.concept).synonyms.length > 0 && (
                      <code>{shown(c.concept).synonyms.slice(0, 6).join(' · ')}</code>
                    )}
                  </span>
                  <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
                </button>
              </li>
            ))}
        </ul>
      )}
      {list === 'concepts' && (
        <section className="item-group definitions">
          <h5>
            {t('define.section')} <span>{scope.snapshot.terms?.length ?? 0}</span>
          </h5>
          <Terms
            terms={(scope.snapshot.terms ?? []).filter((term) =>
              matches(words, term.term, term.meaning, ...term.synonyms, ...formWords(term)),
            )}
            tables={tables}
            snapshot={scope.snapshot}
            onFocus={onFocus}
          />
        </section>
      )}
      {list === 'tables' && <Tables scope={scope} words={words} onFocus={onFocus} />}
      {list === 'joins' && (
        <div className="item-list-tools">
          <JoinAddButton projectId={scope.snapshot.project_id} tables={scope.tables} />
        </div>
      )}
      {list === 'joins' && (
        <ul className="item-list">
          {scope.joins
            .filter((j) => {
              const child = tables.get(j.child_table);
              const parent = tables.get(j.parent_table);
              return matches(
                words,
                child && tableTitle(child),
                parent && tableTitle(parent),
                j.child_table,
                j.parent_table,
                ...j.pairs.flat(),
              );
            })
            .map((join) => {
              const child = tables.get(join.child_table);
              const parent = tables.get(join.parent_table);
              return (
                <li key={join.id} className="item">
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onFocus({ kind: 'join', id: join.id })}
                  >
                    <span>
                      <strong>
                        {child ? tableTitle(child) : join.child_table}
                        <ArrowRight size={12} className="inline-arrow" aria-hidden="true" />
                        {parent ? tableTitle(parent) : join.parent_table}
                      </strong>
                      {join.pairs.map(([c, p]) => (
                        <code key={c}>
                          {c} = {p}
                        </code>
                      ))}
                    </span>
                    <Coverage share={join.coverage} partial={!join.inner_safe} />
                  </button>
                </li>
              );
            })}
        </ul>
      )}
      {list === 'metrics' && <Metrics scope={scope} words={words} onFocus={onFocus} />}
      {list === 'codes' && (
        <ul className="item-list">
          {codeDomains(scope)
            .filter((d) => matches(words, d.code_column, ...Object.entries(d.values).flat()))
            .map((domain) => {
              const table = tables.get(domain.table);
              const column = table?.columns.find((c) => c.name === domain.code_column);
              return (
                <li key={domain.id} className="item">
                  <button
                    type="button"
                    className="item-head"
                    onClick={() =>
                      onFocus({
                        kind: 'table',
                        id: domain.table,
                        tab: 'columns',
                        item: domain.code_column,
                      })
                    }
                  >
                    <span>
                      <strong>{shownLabel(column ?? {}, domain.code_column)}</strong>
                      <small>
                        {table ? tableTitle(table) : domain.table} ·{' '}
                        {t('lists.codeCount', { count: Object.keys(domain.values).length })}
                      </small>
                      {domain.conditions.map(([c, v]) => (
                        <code key={c} className="join-scope">
                          {columnName(table, c)} = {v}
                        </code>
                      ))}
                    </span>
                    <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
                  </button>
                  <div className="item-body">
                    <CodeValues domain={domain} limit={12} />
                  </div>
                </li>
              );
            })}
        </ul>
      )}

      {list === 'proposals' && <ReviewLauncher scope={scope} onFocus={onFocus} />}
    </div>
  );
}

function Tables({ scope, words, onFocus }: { scope: KnowledgeScope; words: string; onFocus: Go }) {
  const { t } = useTranslation('knowledge');
  const metricCount = new Map<string, number>();
  for (const m of scope.metrics) {
    if (m.status === 'valid') metricCount.set(m.table, (metricCount.get(m.table) ?? 0) + 1);
  }
  return (
    <>
      {LANES.map(({ lane, title, caption }) => {
        const tables = scope.tables.filter(
          (t) =>
            laneOf(t) === lane && matches(words, t.label, t.name, t.description, ...formWords(t)),
        );
        if (!tables.length) return null;
        return (
          <section key={lane} className="item-group" data-lane={lane}>
            <h5>
              {title} <span>{tables.length}</span>
            </h5>
            <p className="inspector-note">{caption}</p>
            <ul className="item-list">
              {tables.map((table) => (
                <li key={table.id} className="item">
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onFocus({ kind: 'table', id: table.id })}
                  >
                    <span>
                      <strong>{tableTitle(table)}</strong>
                      <code>{table.name}</code>
                    </span>
                    <span className="item-tags">
                      {(metricCount.get(table.id) ?? 0) > 0 && (
                        <span className="tag">ƒ {metricCount.get(table.id)}</span>
                      )}
                      {table.rows !== null && (
                        <span className="tag muted">
                          {t('lists.rows', { rows: fullKo(table.rows) })}
                        </span>
                      )}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </>
  );
}

function Metrics({ scope, words, onFocus }: { scope: KnowledgeScope; words: string; onFocus: Go }) {
  return (
    <>
      {scope.tables.map((table) => {
        const metrics = scope.metrics.filter(
          (m) =>
            m.table === table.id && matches(words, m.label, m.name, ...m.synonyms, ...formWords(m)),
        );
        if (!metrics.length) return null;
        return (
          <section key={table.id} className="item-group">
            <h5>
              {tableTitle(table)} <span>{metrics.length}</span>
            </h5>
            <ul className="item-list">
              {metrics.map((metric) => (
                <li key={metric.id} className="item" data-status={metric.status}>
                  <button
                    type="button"
                    className="item-head"
                    onClick={() =>
                      onFocus({ kind: 'table', id: table.id, tab: 'metrics', item: metric.id })
                    }
                  >
                    <span>
                      <strong>{shownLabel(metric, metric.name)}</strong>
                      <small>{describeMetric(metric, table, scope.snapshot.metrics)}</small>
                    </span>
                    <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </>
  );
}

const learnedAt = () =>
  new Intl.DateTimeFormat(locale(), {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });

/** The concepts this project's people defined (in words, or answering a question back),
 * newest first: each drawn as its definition where it was defined in words. */
function Terms({
  terms,
  tables,
  snapshot,
  onFocus,
}: {
  terms: TermKnowledge[];
  tables: Map<string, TableKnowledge>;
  snapshot: KnowledgeSnapshot;
  onFocus: Go;
}) {
  const { t } = useTranslation('knowledge');
  const adding = (
    <div className="item-list-tools">
      <MeaningLinkButton snapshot={snapshot} />
    </div>
  );
  if (!terms.length) {
    return (
      <>
        {adding}
        <MeaningList snapshot={snapshot} />
        <p className="inspector-note">{t('lists.noTerms')}</p>
      </>
    );
  }
  return (
    <>
      {adding}
      <MeaningList snapshot={snapshot} />
      <ul className="item-list">
        {[...terms].reverse().map((term) => {
          // The term is the project's own word; its meaning and other words in the reader's language.
          const said = shown({
            label: term.term,
            description: term.meaning,
            synonyms: term.synonyms,
            i18n: term.i18n,
          });
          return (
            <li key={term.term} className="item term">
              <div className="item-body">
                <span className="item-edit-row">
                  <strong className="term-word">{term.term}</strong>
                  <ConceptDefineButton
                    snapshot={snapshot}
                    taken={[term.term]}
                    again={{ name: term.term, meaning: term.meaning }}
                  />
                  <TermEdit term={term} />
                </span>
                {term.structure ? (
                  <DefinitionTree
                    name={said.label || term.term}
                    structure={term.structure}
                    parent={definitionParent(snapshot, term.structure.table)}
                    snapshot={snapshot}
                  />
                ) : (
                  <p>{said.description}</p>
                )}
                {said.synonyms.length > 0 && (
                  <p className="chips">
                    {said.synonyms.map((s) => (
                      <span key={s}>{s}</span>
                    ))}
                  </p>
                )}
                <div className="item-refs" hidden={Boolean(term.structure)}>
                  <h6>{t('lists.refersTo')}</h6>
                  {term.refers.map((ref, i) => {
                    const table = ref.table ? tables.get(ref.table) : undefined;
                    return (
                      <button
                        key={i}
                        type="button"
                        disabled={!table}
                        onClick={() =>
                          table &&
                          onFocus(
                            ref.column
                              ? { kind: 'table', id: table.id, tab: 'columns', item: ref.column }
                              : { kind: 'table', id: table.id },
                          )
                        }
                      >
                        {[
                          table ? tableTitle(table) : ref.table,
                          ref.column && columnName(table, ref.column),
                          ref.values?.join(', '),
                        ]
                          .filter(Boolean)
                          .join(' · ')}
                      </button>
                    );
                  })}
                </div>
                <small className="term-source">
                  {t('lists.fromConversation', {
                    date: learnedAt().format(new Date(term.added_at)),
                  })}
                </small>
              </div>
            </li>
          );
        })}
      </ul>
    </>
  );
}
