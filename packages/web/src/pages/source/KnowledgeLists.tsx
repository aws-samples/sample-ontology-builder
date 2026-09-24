import { ArrowRight, ChevronRight } from 'lucide-react';
import { fullKo, percent } from '../../lib/format';
import {
  columnName,
  describeMetric,
  exclusionHeldBack,
  proposalsOf,
  proposedBy,
  tableTitle,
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
import { DraftButton, PendingChanges, TermEdit } from './KnowledgeEditor';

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
      return proposalsOf(scope.tables, scope.metrics).length;
  }
}

function codeDomains(scope: KnowledgeScope) {
  const ids = new Set(scope.tables.map((t) => t.id));
  return scope.snapshot.code_domains.filter((d) => ids.has(d.table));
}

const PLACEHOLDER: Partial<Record<ListKind, string>> = {
  concepts: '개념 이름·다른 이름 찾기',
  tables: '테이블 이름·뜻 찾기',
  joins: '테이블·컬럼 찾기',
  metrics: '지표 이름·동의어 찾기',
  codes: '코드·이름 찾기',
};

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
  const setWords = (next: string) => onFocus({ kind: 'list', list, words: next }, true);
  const tables = new Map(scope.snapshot.tables.map((t) => [t.id, t]));
  const placeholder = PLACEHOLDER[list];
  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind">목록</p>
        <h3>
          {LIST_TITLE[list]} <span className="inspector-count">{listCount(list, scope)}</span>
        </h3>
      </header>
      {placeholder && <Filter value={words} placeholder={placeholder} onChange={setWords} />}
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
                      테이블 {c.tables.length} · 지표 {c.metrics.length}
                      {c.terms.length > 0 && ` · 배운 용어 ${c.terms.length}`}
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
                        {Object.keys(domain.values).length}개 코드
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
          <PendingChanges projectId={scope.snapshot.project_id} snapshot={scope.snapshot} />
          <Proposals
            projectId={scope.snapshot.project_id}
            proposals={proposalsOf(scope.tables, scope.metrics)}
            onFocus={onFocus}
          />
        </>
      )}
    </div>
  );
}

function Tables({ scope, words, onFocus }: { scope: KnowledgeScope; words: string; onFocus: Go }) {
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
                        <span className="tag muted">{fullKo(table.rows)}행</span>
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
                      <small>{describeMetric(metric, table)}</small>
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

const learnedAt = new Intl.DateTimeFormat('ko', {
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
  if (!terms.length) {
    return (
      <p className="inspector-note">
        아직 배운 용어가 없습니다. 질문에서 모르는 말을 되물어 답을 받거나, 답이 스스로 판단한 말을
        확인하면 여기에 쌓입니다.
      </p>
    );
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
              <h6>가리키는 것</h6>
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
              대화에서 · {learnedAt.format(new Date(term.added_at))}
            </small>
          </div>
        </li>
      ))}
    </ul>
  );
}

/** What the latest analysis saw differently from the knowledge in use. */
function Proposals({
  projectId,
  proposals,
  onFocus,
}: {
  projectId: string;
  proposals: Proposal[];
  onFocus: Go;
}) {
  if (!proposals.length) {
    return <p className="inspector-note">검토할 제안이 없습니다.</p>;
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
      <p className="inspector-note">
        재분석이 이미 쓰고 있는 정의와 다르게 본 곳입니다. 지금 정의가 그대로 쓰이고, 제안은
        받아들여야 바뀝니다. 다음 재분석은 제안을 새로 만듭니다.
      </p>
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
                    지표 정의 · {p.table ? tableTitle(p.table) : p.metric.table}
                  </small>
                  <strong>{p.metric.label}</strong>
                </span>
                <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
              </button>
              <ProposalDiff metric={p.metric} table={p.table} />
              <div className="proposal-actions">
                <DraftButton
                  change={{ kind: 'proposal.accept', metric: p.metric.id }}
                  tone="accept"
                >
                  제안대로 바꾸기
                </DraftButton>
                <DraftButton
                  change={{ kind: 'proposal.reject', metric: p.metric.id }}
                  tone="reject"
                >
                  지금 정의 유지
                </DraftButton>
              </div>
            </li>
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
                  <small className="proposal-kind">집계 제외 · {tableTitle(p.table)}</small>
                  <strong>
                    {p.column.label || p.column.name} = {p.column.proposed_exclusion} 인 행 빼기
                  </strong>
                  {typeof p.column.excluded_rows === 'number' && p.table.rows ? (
                    <small>
                      최신일 {fullKo(p.column.excluded_rows)}행 (
                      {percent(p.column.excluded_rows / p.table.rows)})
                    </small>
                  ) : null}
                </span>
                <ChevronRight size={14} className="item-chevron" aria-hidden="true" />
              </button>
              <p className="inspector-note proposal-why">
                자동으로 적용하지 않은 이유: {exclusionHeldBack(p.table)}
              </p>
              <div className="proposal-actions">
                <DraftButton
                  change={{
                    kind: 'exclusion.set',
                    table: p.table.id,
                    column: p.column.name,
                    value: p.column.proposed_exclusion ?? null,
                  }}
                  tone="accept"
                >
                  적용
                </DraftButton>
                <DraftButton
                  change={{ kind: 'exclusion.reject', table: p.table.id, column: p.column.name }}
                  tone="reject"
                >
                  거절
                </DraftButton>
              </div>
            </li>
          ),
        )}
      </ul>
    </>
  );
}
