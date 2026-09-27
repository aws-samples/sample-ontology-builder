import { ArrowRight, ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import i18n, { locale } from '../../i18n';
import { fullKo, percent } from '../../lib/format';
import {
  columnName,
  describeMetric,
  exclusionHeldBack,
  proposalsOf,
  proposedBy,
  tableTitle,
  type ColumnKnowledge,
  type MetricKnowledge,
  type Proposal,
  type TableKnowledge,
  type TermKnowledge,
} from '../../lib/knowledge';
import { LANES, laneOf } from '../../lib/knowledge-map';
import {
  CodeValues,
  Coverage,
  Filter,
  ProposalDiff,
  ProposalOrigin,
  matches,
} from './inspector-parts';
import { LIST_TITLE, type Focus, type KnowledgeScope, type ListKind } from './knowledge-focus';
import { ConceptAddButton, DraftButton, PendingChanges, TermEdit } from './KnowledgeEditor';

type Go = (focus: Focus, replace?: boolean) => void;

export function listCount(list: ListKind, scope: KnowledgeScope): number {
  switch (list) {
    case 'concepts':
      return scope.concepts.concepts.length;
    case 'tables':
      return scope.tables.length;
    case 'joins':
      return scope.joins.length;
    case 'metrics':
      return scope.metrics.filter((m) => m.status === 'valid').length;
    case 'codes':
      return codeDomains(scope).length;
    case 'terms':
      return scope.snapshot.terms?.length ?? 0;
    case 'proposals':
      // What the analysis proposes and what people's changes wait for: one count everywhere.
      return proposalsOf(scope.tables, scope.metrics).length + scope.pending.length;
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
          ...(info.isolated ? [i18n.t('knowledge:lists.notConnected')] : []),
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
                    <strong>{info.concept.label}</strong>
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
            .filter((c) => matches(words, c.concept.label, c.concept.name, ...c.concept.synonyms))
            .map((c) => (
              <li key={c.concept.name} className="item">
                <button
                  type="button"
                  className="item-head"
                  onClick={() => onFocus({ kind: 'concept', id: c.concept.name })}
                >
                  <span>
                    <strong>{c.concept.label}</strong>
                    <small>
                      {t('lists.counts', { tables: c.tables.length, metrics: c.metrics.length })}
                      {c.terms.length > 0 && t('lists.learnedTerms', { count: c.terms.length })}
                    </small>
                    {c.concept.synonyms.length > 0 && (
                      <code>{c.concept.synonyms.slice(0, 6).join(' · ')}</code>
                    )}
                  </span>
                  <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
                </button>
              </li>
            ))}
        </ul>
      )}
      {list === 'tables' && <Tables scope={scope} words={words} onFocus={onFocus} />}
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
                      <strong>{column?.label || domain.code_column}</strong>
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
      {list === 'terms' && (
        <Terms terms={scope.snapshot.terms ?? []} tables={tables} onFocus={onFocus} />
      )}
      {list === 'proposals' && (
        <>
          {scope.pending.length > 0 && (
            <PendingChanges projectId={scope.snapshot.project_id} snapshot={scope.snapshot} />
          )}
          <Proposals
            projectId={scope.snapshot.project_id}
            proposals={proposalsOf(scope.tables, scope.metrics)}
            metrics={scope.snapshot.metrics}
            onFocus={onFocus}
          />
        </>
      )}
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
          (t) => laneOf(t) === lane && matches(words, t.label, t.name, t.description),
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
          (m) => m.table === table.id && matches(words, m.label, m.name, ...m.synonyms),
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
                      <strong>{metric.label}</strong>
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

/** Words this project's users taught it in conversations, newest first. */
function Terms({
  terms,
  tables,
  onFocus,
}: {
  terms: TermKnowledge[];
  tables: Map<string, TableKnowledge>;
  onFocus: Go;
}) {
  const { t } = useTranslation('knowledge');
  if (!terms.length) {
    return <p className="inspector-note">{t('lists.noTerms')}</p>;
  }
  return (
    <ul className="item-list">
      {[...terms].reverse().map((term) => (
        <li key={term.term} className="item term">
          <div className="item-body">
            <span className="item-edit-row">
              <strong className="term-word">{term.term}</strong>
              <TermEdit term={term} />
            </span>
            <p>{term.meaning}</p>
            {term.synonyms.length > 0 && (
              <p className="chips">
                {term.synonyms.map((s) => (
                  <span key={s}>{s}</span>
                ))}
              </p>
            )}
            <div className="item-refs">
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
              {t('lists.fromConversation', { date: learnedAt().format(new Date(term.added_at)) })}
            </small>
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Whom the analysis said an exclusion is about, and why. */
function ScopeSaid({ column }: { column: ColumnKnowledge }) {
  const { t } = useTranslation('knowledge');
  if (!column.proposed_exclusion_scope) return null;
  return (
    <p className="inspector-note proposal-why">
      {t('lists.scopeSaid', { scope: t(`scope.${column.proposed_exclusion_scope}`) })}
      {column.proposed_exclusion_scope_reason
        ? ` ${t('lists.scopeReason', { reason: column.proposed_exclusion_scope_reason })}`
        : ''}
    </p>
  );
}

/** Whom a rule in force is about, as the analysis proposed it: confirmed, or the other. */
function ScopeProposal({
  proposal,
  onFocus,
}: {
  proposal: Extract<Proposal, { kind: 'exclusion_scope' }>;
  onFocus: Go;
}) {
  const { t } = useTranslation('knowledge');
  const { table, column } = proposal;
  const proposed = column.proposed_exclusion_scope ?? 'row';
  const other = proposed === 'entity' ? 'row' : 'entity';
  const decide = (scope: 'entity' | 'row') => ({
    kind: 'exclusion.set' as const,
    table: table.id,
    column: column.name,
    value: column.excludes_rows_when ?? null,
    scope,
  });
  return (
    <li className="item proposal">
      <button
        type="button"
        className="item-head"
        onClick={() => onFocus({ kind: 'table', id: table.id, tab: 'columns', item: column.name })}
      >
        <span>
          <small className="proposal-kind">
            {t('lists.exclusionScope', { table: tableTitle(table) })}
          </small>
          <strong>
            {t('lists.scopeOf', {
              column: column.label || column.name,
              value: column.excludes_rows_when ?? '',
              scope: t(`scope.${proposed}`),
            })}
          </strong>
        </span>
        <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
      </button>
      <ScopeSaid column={column} />
      <div className="proposal-actions">
        <DraftButton change={decide(proposed)} tone="accept">
          {t('lists.confirm')}
        </DraftButton>
        <DraftButton change={decide(other)} tone="reject">
          {t('lists.scopeInstead', { scope: t(`scope.${other}`) })}
        </DraftButton>
      </div>
    </li>
  );
}

/** A value the analysis measured to stand for "no value" in a column, to confirm or decline. */
function NoValueProposal({
  proposal,
  onFocus,
}: {
  proposal: Extract<Proposal, { kind: 'no_value' }>;
  onFocus: Go;
}) {
  const { t } = useTranslation('knowledge');
  const { table, column } = proposal;
  const value = column.proposed_no_value_marker ?? '';
  const share = column.proposed_no_value_share;
  return (
    <li className="item proposal">
      <button
        type="button"
        className="item-head"
        onClick={() => onFocus({ kind: 'table', id: table.id, tab: 'columns', item: column.name })}
      >
        <span>
          <small className="proposal-kind">
            {t('lists.noValue', { table: tableTitle(table) })}
          </small>
          <strong>{t('lists.noValueMeans', { column: column.label || column.name, value })}</strong>
          {typeof share === 'number' ? (
            <small>{t('lists.noValueShare', { share: percent(share) })}</small>
          ) : null}
        </span>
        <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
      </button>
      <p className="inspector-note proposal-why">
        {typeof share === 'number' ? t('lists.noValueWhy') : t('lists.noValueKept')}
      </p>
      <div className="proposal-actions">
        <DraftButton
          change={{
            kind: 'column.update',
            table: table.id,
            column: column.name,
            no_value_marker: value,
          }}
          tone="accept"
        >
          {t('lists.confirm')}
        </DraftButton>
        <DraftButton
          change={{
            kind: 'column.update',
            table: table.id,
            column: column.name,
            declined_no_value_marker: value,
          }}
          tone="reject"
        >
          {t('lists.reject')}
        </DraftButton>
      </div>
    </li>
  );
}

/** What the latest analysis saw differently from the knowledge in use. */
function Proposals({
  projectId,
  proposals,
  metrics,
  onFocus,
}: {
  projectId: string;
  proposals: Proposal[];
  /** Every metric, for the ones a ratio is divided by. */
  metrics: MetricKnowledge[];
  onFocus: Go;
}) {
  const { t } = useTranslation('knowledge');
  if (!proposals.length) {
    return <p className="inspector-note">{t('lists.noProposals')}</p>;
  }
  // One line per analysis the proposals came from.
  const origins = new Map<string, { sourceId: string; runId: string | null }>();
  for (const p of proposals) {
    if (!p.table) continue;
    const runId = proposedBy(p);
    origins.set(`${p.table.source_id}:${runId}`, { sourceId: p.table.source_id, runId });
  }
  return (
    <>
      {[...origins].map(([key, origin]) => (
        <ProposalOrigin key={key} projectId={projectId} {...origin} />
      ))}
      <p className="inspector-note">{t('lists.proposalsNote')}</p>
      <ul className="item-list">
        {proposals.map((p) =>
          p.kind === 'metric' ? (
            <li key={`m:${p.metric.id}`} className="item proposal">
              <button
                type="button"
                className="item-head"
                onClick={() =>
                  onFocus({ kind: 'table', id: p.metric.table, tab: 'metrics', item: p.metric.id })
                }
              >
                <span>
                  <small className="proposal-kind">
                    {t('lists.metricDefinition', {
                      table: p.table ? tableTitle(p.table) : p.metric.table,
                    })}
                  </small>
                  <strong>{p.metric.label}</strong>
                </span>
                <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
              </button>
              <ProposalDiff metric={p.metric} table={p.table} metrics={metrics} />
              <div className="proposal-actions">
                <DraftButton
                  change={{ kind: 'proposal.accept', metric: p.metric.id }}
                  tone="accept"
                >
                  {t('lists.acceptProposal')}
                </DraftButton>
                <DraftButton
                  change={{ kind: 'proposal.reject', metric: p.metric.id }}
                  tone="reject"
                >
                  {t('lists.keepDefinition')}
                </DraftButton>
              </div>
            </li>
          ) : p.kind === 'exclusion_scope' ? (
            <ScopeProposal
              key={`s:${p.table.id}:${p.column.name}`}
              proposal={p}
              onFocus={onFocus}
            />
          ) : p.kind === 'no_value' ? (
            <NoValueProposal
              key={`n:${p.table.id}:${p.column.name}`}
              proposal={p}
              onFocus={onFocus}
            />
          ) : (
            <li key={`e:${p.table.id}:${p.column.name}`} className="item proposal">
              <button
                type="button"
                className="item-head"
                onClick={() =>
                  onFocus({ kind: 'table', id: p.table.id, tab: 'columns', item: p.column.name })
                }
              >
                <span>
                  <small className="proposal-kind">
                    {t('lists.exclusion', { table: tableTitle(p.table) })}
                  </small>
                  <strong>
                    {t('lists.excludeRows', {
                      column: p.column.label || p.column.name,
                      value: p.column.proposed_exclusion ?? '',
                    })}
                  </strong>
                  {typeof p.column.excluded_rows === 'number' && p.table.rows ? (
                    <small>
                      {t('lists.latestRows', {
                        rows: fullKo(p.column.excluded_rows),
                        share: percent(p.column.excluded_rows / p.table.rows),
                      })}
                    </small>
                  ) : null}
                </span>
                <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
              </button>
              <p className="inspector-note proposal-why">
                {t('lists.whyHeldBack', { reason: exclusionHeldBack(p.table) })}
              </p>
              <ScopeSaid column={p.column} />
              <div className="proposal-actions">
                <DraftButton
                  change={{
                    kind: 'exclusion.set',
                    table: p.table.id,
                    column: p.column.name,
                    value: p.column.proposed_exclusion ?? null,
                    ...(p.column.proposed_exclusion_scope
                      ? { scope: p.column.proposed_exclusion_scope }
                      : {}),
                  }}
                  tone="accept"
                >
                  {t('lists.apply')}
                </DraftButton>
                <DraftButton
                  change={{ kind: 'exclusion.reject', table: p.table.id, column: p.column.name }}
                  tone="reject"
                >
                  {t('lists.reject')}
                </DraftButton>
              </div>
            </li>
          ),
        )}
      </ul>
    </>
  );
}
