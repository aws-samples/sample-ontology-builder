import { ArrowLeft, ArrowRight, CheckCircle2, CircleHelp, GitPullRequestArrow } from 'lucide-react';
import { fullKo, percent } from '../../lib/format';
import {
  COLUMN_ROLE,
  TABLE_ROLE,
  describeMetric,
  tableTitle,
  type CodeDomain,
  type ColumnKnowledge,
  type ColumnRole,
  type JoinKnowledge,
  type KnowledgeSnapshot,
  type TableKnowledge,
  type TermKnowledge,
} from '../../lib/knowledge';
import type { Selection } from './KnowledgeMap';

const COLUMN_ORDER: ColumnRole[] = [
  'time',
  'identifier',
  'code',
  'dimension',
  'measure',
  'attribute',
  'other',
];

export function KnowledgeInspector({
  snapshot,
  selection,
  onSelect,
}: {
  snapshot: KnowledgeSnapshot;
  selection: Selection;
  onSelect: (selection: Selection) => void;
}) {
  const tables = new Map(snapshot.tables.map((t) => [t.id, t]));
  if (selection?.kind === 'join') {
    const join = snapshot.joins.find((j) => j.id === selection.id);
    if (join) return <JoinDetail join={join} tables={tables} onSelect={onSelect} />;
  }
  if (selection?.kind === 'table') {
    const table = tables.get(selection.id);
    if (table)
      return <TableDetail table={table} snapshot={snapshot} tables={tables} onSelect={onSelect} />;
  }
  const terms = snapshot.terms ?? [];
  return (
    <div className="inspector-empty">
      {terms.length > 0 && <Terms terms={terms} tables={tables} onSelect={onSelect} />}
      <h3>무엇을 알게 되었나</h3>
      <p>
        왼쪽은 <strong>사건</strong>(한 행이 결제 한 건 같은 일), 가운데는{' '}
        <strong>일별 상태</strong>(유저·캐릭터의 하루치), 오른쪽은 <strong>기준정보</strong>
        (국가·서버·코드 이름)입니다.
      </p>
      <p>
        선은 실제 값을 비교해 확인한 조인이고, 화살표는 여러 행이 하나를 가리키는 방향(N:1)입니다.
        점선은 일부 행만 짝을 찾은 조인입니다.
      </p>
      <p>카드를 눌러 테이블의 의미·지표·컬럼을, 선을 눌러 조인 근거를 보세요.</p>
    </div>
  );
}

function column(table: TableKnowledge | undefined, name: string): string {
  const found = table?.columns.find((c) => c.name === name);
  return found?.label ? `${found.label}(${name})` : name;
}

function JoinSentence({
  join,
  tables,
}: {
  join: JoinKnowledge;
  tables: Map<string, TableKnowledge>;
}) {
  const child = tables.get(join.child_table);
  const parent = tables.get(join.parent_table);
  return (
    <>
      <strong>{child ? tableTitle(child) : join.child_table}</strong>의{' '}
      {join.cardinality === '1:1' ? '한 행은' : '여러 행이'}{' '}
      <strong>{parent ? tableTitle(parent) : join.parent_table}</strong>의 한 행을 가리킵니다.
    </>
  );
}

function JoinDetail({
  join,
  tables,
  onSelect,
}: {
  join: JoinKnowledge;
  tables: Map<string, TableKnowledge>;
  onSelect: (selection: Selection) => void;
}) {
  const child = tables.get(join.child_table);
  const parent = tables.get(join.parent_table);
  return (
    <div className="inspector">
      <p className="inspector-kind">조인 · {join.cardinality}</p>
      <h3>
        {child ? tableTitle(child) : join.child_table} →{' '}
        {parent ? tableTitle(parent) : join.parent_table}
      </h3>
      <p className="inspector-lead">
        <JoinSentence join={join} tables={tables} />
      </p>
      <dl className="inspector-facts">
        <div>
          <dt>연결 조건</dt>
          <dd>
            {join.pairs.map(([c, p]) => (
              <span key={c} className="join-pair">
                {column(child, c)} = {column(parent, p)}
              </span>
            ))}
            {join.parent_conditions.map(([c, v]) => (
              <span key={c} className="join-pair join-scope">
                {column(parent, c)} = {v}
              </span>
            ))}
          </dd>
        </div>
        <div>
          <dt>짝을 찾은 행</dt>
          <dd>
            {join.coverage === null ? '측정값 없음' : percent(join.coverage)}
            <span className="inspector-note">
              {join.inner_safe
                ? '거의 모든 행이 짝이 있어 안전하게 연결됩니다.'
                : '짝이 없는 행이 있어, 질문에 답할 때 이 행들을 버리지 않도록 LEFT JOIN으로 연결합니다.'}
            </span>
          </dd>
        </div>
        {join.parent_conditions.length > 0 && (
          <div>
            <dt>코드 그룹</dt>
            <dd>공통 코드 표 중 이 그룹의 코드만 연결합니다.</dd>
          </div>
        )}
      </dl>
      <div className="inspector-links">
        {child && (
          <button type="button" onClick={() => onSelect({ kind: 'table', id: child.id })}>
            <ArrowLeft size={14} aria-hidden="true" />
            {tableTitle(child)}
          </button>
        )}
        {parent && (
          <button type="button" onClick={() => onSelect({ kind: 'table', id: parent.id })}>
            {tableTitle(parent)}
            <ArrowRight size={14} aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  );
}

function CodeValues({
  column: c,
  domain,
}: {
  column: ColumnKnowledge;
  domain: CodeDomain | undefined;
}) {
  const entries = domain
    ? Object.entries(domain.values).slice(0, 8)
    : c.values.slice(0, 8).map((v) => [v, ''] as const);
  if (!entries.length) return null;
  return (
    <span className="code-values">
      {entries.map(([code, name]) => (
        <span key={code} className="code-chip" title={name || undefined}>
          {code}
          {name && name !== code && <small>{name}</small>}
        </span>
      ))}
    </span>
  );
}

function TableDetail({
  table,
  snapshot,
  tables,
  onSelect,
}: {
  table: TableKnowledge;
  snapshot: KnowledgeSnapshot;
  tables: Map<string, TableKnowledge>;
  onSelect: (selection: Selection) => void;
}) {
  const metrics = snapshot.metrics.filter((m) => m.table === table.id);
  const exclusions = table.columns.filter((c) => Boolean(c.excludes_rows_when));
  const namedBy = (snapshot.terms ?? []).filter((t) => t.refers.some((r) => r.table === table.id));
  const proposals = table.columns.filter((c) => Boolean(c.proposed_exclusion));
  const outgoing = snapshot.joins.filter((j) => j.child_table === table.id);
  const incoming = snapshot.joins.filter((j) => j.parent_table === table.id);
  const domains = new Map(snapshot.code_domains.map((d) => [d.id, d]));
  const newest = table.temporal_partition_keys
    .map((k) => table.latest_partition[k])
    .filter(Boolean);
  const groups = COLUMN_ORDER.map(
    (role) => [role, table.columns.filter((c) => c.role === role)] as const,
  ).filter(([, columns]) => columns.length);
  return (
    <div className="inspector">
      <p className="inspector-kind" data-role={table.role}>
        {TABLE_ROLE[table.role]} · <code>{table.id}</code>
      </p>
      <h3>{tableTitle(table)}</h3>
      {table.description && <p className="inspector-lead">{table.description}</p>}
      {namedBy.length > 0 && (
        <p className="inspector-named">
          이렇게도 부릅니다{' '}
          {namedBy.map((t) => (
            <span key={t.term}>#{t.term}</span>
          ))}
        </p>
      )}
      <dl className="inspector-facts">
        {table.grain && (
          <div>
            <dt>한 행은</dt>
            <dd>{table.grain}</dd>
          </div>
        )}
        {table.rows !== null && (
          <div>
            <dt>{newest.length ? `${newest.join(' · ')} 하루` : '행 수'}</dt>
            <dd>{fullKo(table.rows)}행</dd>
          </div>
        )}
        {exclusions.length > 0 && (
          <div>
            <dt>집계에서 빼는 행</dt>
            <dd>
              {exclusions.map((c) => (
                <span key={c.name} className="exclusion">
                  {c.label || c.name} = {c.excludes_rows_when}
                  {typeof c.excluded_rows === 'number' && (
                    <small> · 최신일 {fullKo(c.excluded_rows)}행</small>
                  )}
                </span>
              ))}
              <span className="inspector-note">
                분석이 이 컬럼을 제외 표시로 판단했습니다. 이 테이블의 모든 지표와 질문에
                적용됩니다.
              </span>
            </dd>
          </div>
        )}
        {proposals.length > 0 && (
          <div>
            <dt>검토할 제안</dt>
            <dd>
              {proposals.map((c) => (
                <span key={c.name} className="exclusion-proposal">
                  {c.label || c.name} = {c.proposed_exclusion} 인 행 빼기
                  {typeof c.excluded_rows === 'number' && table.rows ? (
                    <small>
                      {' '}
                      · 최신일 {fullKo(c.excluded_rows)}행 ({percent(c.excluded_rows / table.rows)})
                    </small>
                  ) : null}
                </span>
              ))}
              <span className="inspector-note">
                분석이 제외 표시로 보았지만 자동으로 적용하지 않았습니다.{' '}
                {table.role === 'dimension' || table.role === 'dictionary'
                  ? '기준정보 표는 이름을 주는 표라 행을 빼지 않습니다.'
                  : '예외 표시라 하기엔 해당 행이 많습니다.'}
              </span>
            </dd>
          </div>
        )}
        <div>
          <dt>행을 구분하는 키</dt>
          <dd>
            <span className={`key-state${table.key_verified ? ' verified' : ''}`}>
              {table.key_verified ? (
                <CheckCircle2 size={14} aria-hidden="true" />
              ) : (
                <CircleHelp size={14} aria-hidden="true" />
              )}
              {table.key_columns.length ? table.key_columns.join(' + ') : '없음'}
            </span>
            <span className="inspector-note">
              {table.key_verified
                ? '최신 파티션에서 세어 보니 겹치는 행이 없었습니다.'
                : '겹치지 않는 키를 확인하지 못했습니다.'}
            </span>
          </dd>
        </div>
      </dl>

      <section className="inspector-section">
        <h4>
          지표 <span>{metrics.filter((m) => m.status === 'valid').length}</span>
        </h4>
        {metrics.length === 0 ? (
          <p className="inspector-note">이 테이블에서 만든 지표가 없습니다.</p>
        ) : (
          <ul className="metric-list">
            {metrics.map((metric) => (
              <li key={metric.id} data-status={metric.status}>
                <strong>{metric.label}</strong>
                <span className="metric-definition">{describeMetric(metric, table)}</span>
                {metric.synonyms.length > 0 && (
                  <span className="metric-synonyms">{metric.synonyms.join(' · ')}</span>
                )}
                {metric.status === 'invalid' && (
                  <span className="metric-problem">사용 안 함: {metric.problems.join(', ')}</span>
                )}
                {metric.proposed && (
                  <span className="metric-proposed">
                    <GitPullRequestArrow size={13} aria-hidden="true" />
                    다시 분석한 정의가 다릅니다: {describeMetric(metric.proposed, table)}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      {(outgoing.length > 0 || incoming.length > 0) && (
        <section className="inspector-section">
          <h4>
            연결 <span>{outgoing.length + incoming.length}</span>
          </h4>
          <ul className="join-list">
            {[...outgoing, ...incoming].map((join) => {
              const other = tables.get(
                join.child_table === table.id ? join.parent_table : join.child_table,
              );
              return (
                <li key={join.id}>
                  <button type="button" onClick={() => onSelect({ kind: 'join', id: join.id })}>
                    {join.child_table === table.id ? (
                      <ArrowRight size={14} aria-hidden="true" />
                    ) : (
                      <ArrowLeft size={14} aria-hidden="true" />
                    )}
                    <span>
                      <strong>{other ? tableTitle(other) : ''}</strong>
                      <small>
                        {join.pairs
                          .map(([c, p]) => (join.child_table === table.id ? c : p))
                          .join(' + ')}{' '}
                        · {join.cardinality} ·{' '}
                        {join.coverage === null ? '' : percent(join.coverage)}
                      </small>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      <section className="inspector-section">
        <h4>
          컬럼 <span>{table.columns.length}</span>
        </h4>
        {groups.map(([role, columns]) => (
          <div key={role} className="column-group">
            <h5>{COLUMN_ROLE[role]}</h5>
            <ul>
              {columns.map((c) => (
                <li key={c.name}>
                  <span className="column-head">
                    <strong>{c.label || c.name}</strong>
                    <code>{c.name}</code>
                    {c.partition_key && <span className="partition-badge">파티션</span>}
                  </span>
                  {c.description && <span className="column-description">{c.description}</span>}
                  {(role === 'code' || role === 'dimension') && (
                    <CodeValues
                      column={c}
                      domain={c.code_domain ? domains.get(c.code_domain) : undefined}
                    />
                  )}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </section>
    </div>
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
  onSelect,
}: {
  terms: TermKnowledge[];
  tables: Map<string, TableKnowledge>;
  onSelect: (selection: Selection) => void;
}) {
  return (
    <section className="inspector-terms">
      <h4>
        대화에서 배운 용어 <span>{terms.length}</span>
      </h4>
      <ul>
        {[...terms].reverse().map((term) => (
          <li key={term.term}>
            <strong>{term.term}</strong>
            <span>{term.meaning}</span>
            <span className="term-refs">
              {term.refers.map((ref, i) => {
                const table = ref.table ? tables.get(ref.table) : undefined;
                return (
                  <button
                    key={i}
                    type="button"
                    disabled={!table}
                    onClick={() => table && onSelect({ kind: 'table', id: table.id })}
                  >
                    {[table ? tableTitle(table) : ref.table, ref.column, ref.values?.join(', ')]
                      .filter(Boolean)
                      .join(' · ')}
                  </button>
                );
              })}
            </span>
            <small>대화에서 · {learnedAt.format(new Date(term.added_at))}</small>
          </li>
        ))}
      </ul>
    </section>
  );
}
