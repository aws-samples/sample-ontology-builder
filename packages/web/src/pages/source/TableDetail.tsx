import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  CircleHelp,
  GitPullRequestArrow,
  Network,
} from 'lucide-react';
import { useState } from 'react';
import { fullKo, percent } from '../../lib/format';
import {
  AGGREGATION,
  COLUMN_ROLE,
  TABLE_ROLE,
  columnName,
  describeMetric,
  exclusionHeldBack,
  metricUses,
  tableTitle,
  type ColumnKnowledge,
  type JoinKnowledge,
  type KnowledgeSnapshot,
  type MetricKnowledge,
  type TableKnowledge,
} from '../../lib/knowledge';
import { orderedColumns } from '../../lib/knowledge-map';
import { CodeValues, Coverage, Filter, matches, useRevealed } from './inspector-parts';
import type { Focus, TableTab } from './knowledge-focus';
import { ColumnEdit, DraftButton, MetricAddButton, MetricEdit, TableEdit } from './KnowledgeEditor';

type Go = (focus: Focus, replace?: boolean) => void;

const label = (table: TableKnowledge | undefined, name: string) =>
  table?.columns.find((c) => c.name === name)?.label || name;

/** One table: a header that stays, and its knowledge split into tabs instead of one long page. */
export function TableDetail({
  table,
  snapshot,
  tables,
  tab = 'overview',
  item,
  drilled,
  onFocus,
  onDrill,
}: {
  table: TableKnowledge;
  snapshot: KnowledgeSnapshot;
  tables: Map<string, TableKnowledge>;
  tab?: TableTab;
  item?: string;
  /** Whether the map already shows this table's columns. */
  drilled: boolean;
  onFocus: Go;
  onDrill: () => void;
}) {
  const metrics = snapshot.metrics.filter((m) => m.table === table.id);
  const joins = snapshot.joins.filter(
    (j) => j.child_table === table.id || j.parent_table === table.id,
  );
  const namedBy = (snapshot.terms ?? []).filter((t) => t.refers.some((r) => r.table === table.id));
  const waiting =
    metrics.filter((m) => m.proposed).length +
    table.columns.filter((c) => c.proposed_exclusion).length;
  const tabs: { tab: TableTab; title: string; count?: number; attention?: boolean }[] = [
    { tab: 'overview', title: '개요', attention: waiting > 0 },
    { tab: 'metrics', title: '지표', count: metrics.filter((m) => m.status === 'valid').length },
    { tab: 'joins', title: '연결', count: joins.length },
    { tab: 'columns', title: '컬럼', count: table.columns.length },
  ];
  const open = (next: TableTab, nextItem?: string) =>
    onFocus({ kind: 'table', id: table.id, tab: next, item: nextItem }, true);

  return (
    <div className="inspector">
      <header className="inspector-head">
        <p className="inspector-kind" data-role={table.role}>
          {TABLE_ROLE[table.role]} · <code>{table.id}</code>
        </p>
        <div className="inspector-title">
          <h3>{tableTitle(table)}</h3>
          <TableEdit key={`${table.id}:${table.label}:${table.description}`} table={table} />
        </div>
        {table.description && <p className="inspector-lead">{table.description}</p>}
        {namedBy.length > 0 && (
          <p className="inspector-named">
            이렇게도 부릅니다{' '}
            {namedBy.map((t) => (
              <button
                key={t.term}
                type="button"
                onClick={() => onFocus({ kind: 'list', list: 'terms' })}
              >
                #{t.term}
              </button>
            ))}
          </p>
        )}
        {!drilled && (
          <button type="button" className="inspector-drill" onClick={onDrill}>
            <Network size={14} aria-hidden="true" />
            컬럼과 연결 펼쳐 보기
          </button>
        )}
      </header>

      <div className="inspector-tabs" role="tablist" aria-label="테이블 지식">
        {tabs.map((t) => (
          <button
            key={t.tab}
            type="button"
            role="tab"
            aria-selected={tab === t.tab}
            onClick={() => open(t.tab)}
          >
            {t.title}
            {t.count !== undefined && <span>{t.count}</span>}
            {t.attention && <i className="tab-attention" aria-label="검토할 제안 있음" />}
          </button>
        ))}
      </div>

      <div role="tabpanel" className="inspector-panel">
        {tab === 'overview' && <Overview table={table} />}
        {tab === 'metrics' && (
          <Metrics
            table={table}
            metrics={metrics}
            item={item}
            onToggle={(id) => open('metrics', id === item ? undefined : id)}
          />
        )}
        {tab === 'joins' && <Joins table={table} joins={joins} tables={tables} onFocus={onFocus} />}
        {tab === 'columns' && (
          <Columns
            table={table}
            snapshot={snapshot}
            tables={tables}
            metrics={metrics}
            joins={joins}
            item={item}
            onToggle={(name) => open('columns', name === item ? undefined : name)}
            onFocus={onFocus}
          />
        )}
      </div>
    </div>
  );
}

function Overview({ table }: { table: TableKnowledge }) {
  const exclusions = table.columns.filter((c) => Boolean(c.excludes_rows_when));
  const proposals = table.columns.filter((c) => Boolean(c.proposed_exclusion));
  const newest = table.temporal_partition_keys
    .map((k) => table.latest_partition[k])
    .filter(Boolean);
  return (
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
              분석이 이 컬럼을 제외 표시로 판단했습니다. 이 테이블의 모든 지표와 질문에 적용됩니다.
            </span>
          </dd>
        </div>
      )}
      {proposals.length > 0 && (
        <div className="fact-attention">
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
              분석이 제외 표시로 보았지만 자동으로 적용하지 않았습니다. {exclusionHeldBack(table)}
            </span>
            {proposals.map((c) => (
              <span key={`decide:${c.name}`} className="proposal-actions">
                <DraftButton
                  change={{
                    kind: 'exclusion.set',
                    table: table.id,
                    column: c.name,
                    value: c.proposed_exclusion ?? null,
                  }}
                  tone="accept"
                >
                  {c.label || c.name} 규칙 적용
                </DraftButton>
                <DraftButton
                  change={{ kind: 'exclusion.reject', table: table.id, column: c.name }}
                  tone="reject"
                >
                  거절
                </DraftButton>
              </span>
            ))}
          </dd>
        </div>
      )}
    </dl>
  );
}

function Metrics({
  table,
  metrics,
  item,
  onToggle,
}: {
  table: TableKnowledge;
  metrics: MetricKnowledge[];
  item?: string;
  onToggle: (id: string) => void;
}) {
  const [words, setWords] = useState('');
  if (!metrics.length) return <p className="inspector-note">이 테이블에서 만든 지표가 없습니다.</p>;
  const shown = metrics.filter((m) => matches(words, m.label, m.name, ...m.synonyms));
  return (
    <>
      <div className="item-list-tools">
        <MetricAddButton table={table} />
      </div>
      {metrics.length > 6 && (
        <Filter value={words} placeholder="지표 이름·동의어 찾기" onChange={setWords} />
      )}
      <ul className="item-list">
        {shown.map((metric) => (
          <MetricItem
            key={metric.id}
            metric={metric}
            table={table}
            open={item === metric.id}
            onToggle={() => onToggle(metric.id)}
          />
        ))}
      </ul>
    </>
  );
}

function MetricItem({
  metric,
  table,
  open,
  onToggle,
}: {
  metric: MetricKnowledge;
  table: TableKnowledge;
  open: boolean;
  onToggle: () => void;
}) {
  const ref = useRevealed<HTMLLIElement>(open);
  const column = (name: string | null) => (name ? columnName(table, name) : '—');
  return (
    <li ref={ref} className="item" data-status={metric.status} data-open={open}>
      <button type="button" className="item-head" aria-expanded={open} onClick={onToggle}>
        <span>
          <strong>{metric.label}</strong>
          <small>{describeMetric(metric, table)}</small>
        </span>
        {metric.proposed && (
          <GitPullRequestArrow size={14} className="item-flag" aria-label="검토할 제안" />
        )}
        <ChevronDown size={14} className="item-chevron" aria-hidden="true" />
      </button>
      {open && (
        <div className="item-body">
          {metric.description && <p>{metric.description}</p>}
          <dl className="item-facts">
            <div>
              <dt>계산</dt>
              <dd>
                {metric.aggregation === 'count' && !metric.target_column
                  ? '행 수'
                  : `${column(metric.target_column)} ${AGGREGATION[metric.aggregation]}`}
              </dd>
            </div>
            {metric.filters.length > 0 && (
              <div>
                <dt>조건</dt>
                <dd>
                  {metric.filters.map((f) => (
                    <code key={f.column}>
                      {columnName(table, f.column)} {f.op}{' '}
                      {Array.isArray(f.value) ? f.value.join(', ') : f.value}
                    </code>
                  ))}
                </dd>
              </div>
            )}
            <div>
              <dt>시간 기준</dt>
              <dd>{column(metric.time_column)}</dd>
            </div>
            {metric.synonyms.length > 0 && (
              <div>
                <dt>이렇게도 묻습니다</dt>
                <dd className="chips">
                  {metric.synonyms.map((s) => (
                    <span key={s}>{s}</span>
                  ))}
                </dd>
              </div>
            )}
          </dl>
          {metric.unknowns.length > 0 && (
            <p className="inspector-note">확정하지 못한 것: {metric.unknowns.join(', ')}</p>
          )}
          {metric.status === 'invalid' && (
            <p className="metric-problem">사용 안 함: {metric.problems.join(', ')}</p>
          )}
          {metric.proposed && (
            <dl className="proposal-diff">
              <div>
                <dt>지금 정의</dt>
                <dd>{describeMetric(metric, table)}</dd>
              </div>
              <div>
                <dt>다시 분석한 정의</dt>
                <dd>{describeMetric(metric.proposed, table)}</dd>
              </div>
            </dl>
          )}
          <div className="item-edit">
            {metric.proposed && (
              <>
                <DraftButton change={{ kind: 'proposal.accept', metric: metric.id }} tone="accept">
                  새 정의로
                </DraftButton>
                <DraftButton change={{ kind: 'proposal.reject', metric: metric.id }} tone="reject">
                  지금대로
                </DraftButton>
              </>
            )}
            <MetricEdit metric={metric} table={table} />
          </div>
        </div>
      )}
    </li>
  );
}

function Joins({
  table,
  joins,
  tables,
  onFocus,
}: {
  table: TableKnowledge;
  joins: JoinKnowledge[];
  tables: Map<string, TableKnowledge>;
  onFocus: Go;
}) {
  if (!joins.length) return <p className="inspector-note">측정으로 확인된 연결이 없습니다.</p>;
  const groups = [
    {
      title: '이 표가 가리키는 표',
      caption: '이 표의 여러 행이 저 표의 한 행을 가리킵니다 (이름·기준정보를 가져옴).',
      list: joins.filter((j) => j.child_table === table.id),
      out: true,
    },
    {
      title: '이 표를 가리키는 표',
      caption: '저 표의 여러 행이 이 표의 한 행을 가리킵니다.',
      list: joins.filter((j) => j.parent_table === table.id),
      out: false,
    },
  ].filter((g) => g.list.length);
  return (
    <>
      {groups.map((group) => (
        <section key={group.title} className="item-group">
          <h5>
            {group.title} <span>{group.list.length}</span>
          </h5>
          <p className="inspector-note">{group.caption}</p>
          <ul className="item-list">
            {group.list.map((join) => {
              const other = tables.get(group.out ? join.parent_table : join.child_table);
              const child = tables.get(join.child_table);
              const parent = tables.get(join.parent_table);
              return (
                <li key={join.id} className="item">
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onFocus({ kind: 'join', id: join.id })}
                  >
                    {group.out ? (
                      <ArrowRight size={14} className="item-lead-icon" aria-hidden="true" />
                    ) : (
                      <ArrowLeft size={14} className="item-lead-icon" aria-hidden="true" />
                    )}
                    <span>
                      <strong>{other ? tableTitle(other) : ''}</strong>
                      {join.pairs.map(([c, p]) => (
                        <small
                          key={c}
                          title={`${join.child_table}.${c} = ${join.parent_table}.${p}`}
                        >
                          {label(child, c)} → {label(parent, p)}
                        </small>
                      ))}
                      {join.parent_conditions.length > 0 && (
                        <code className="join-scope">
                          {join.parent_conditions.map(([, v]) => v).join(' · ')}
                        </code>
                      )}
                    </span>
                    <Coverage share={join.coverage} partial={!join.inner_safe} />
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </>
  );
}

function Columns({
  table,
  snapshot,
  tables,
  metrics,
  joins,
  item,
  onToggle,
  onFocus,
}: {
  table: TableKnowledge;
  snapshot: KnowledgeSnapshot;
  tables: Map<string, TableKnowledge>;
  metrics: MetricKnowledge[];
  joins: JoinKnowledge[];
  item?: string;
  onToggle: (name: string) => void;
  onFocus: Go;
}) {
  const [words, setWords] = useState('');
  const shown = orderedColumns(table).filter(
    (c) => c.name === item || matches(words, c.label, c.name, c.description, ...c.synonyms),
  );
  const groups = new Map<string, ColumnKnowledge[]>();
  for (const c of shown) groups.set(c.role, [...(groups.get(c.role) ?? []), c]);
  return (
    <>
      <Filter value={words} placeholder="컬럼 이름·뜻 찾기" onChange={setWords} />
      {[...groups].map(([role, columns]) => (
        <section key={role} className="item-group">
          <h5>
            {COLUMN_ROLE[role as ColumnKnowledge['role']]} <span>{columns.length}</span>
          </h5>
          <ul className="item-list">
            {columns.map((c) => (
              <ColumnItem
                key={c.name}
                column={c}
                table={table}
                snapshot={snapshot}
                tables={tables}
                metrics={metrics}
                joins={joins}
                open={item === c.name}
                onToggle={() => onToggle(c.name)}
                onFocus={onFocus}
              />
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}

function ColumnItem({
  column: c,
  table,
  snapshot,
  tables,
  metrics,
  joins,
  open,
  onToggle,
  onFocus,
}: {
  column: ColumnKnowledge;
  table: TableKnowledge;
  snapshot: KnowledgeSnapshot;
  tables: Map<string, TableKnowledge>;
  metrics: MetricKnowledge[];
  joins: JoinKnowledge[];
  open: boolean;
  onToggle: () => void;
  onFocus: Go;
}) {
  const ref = useRevealed<HTMLLIElement>(open);
  const links = joins.flatMap((join) =>
    join.pairs
      .filter(([child, parent]) =>
        join.child_table === table.id ? child === c.name : parent === c.name,
      )
      .map(([child, parent]) => ({ join, child, parent })),
  );
  const used = metrics.filter((m) => metricUses(m, c.name));
  const terms = (snapshot.terms ?? []).filter((t) =>
    t.refers.some((r) => r.table === table.id && r.column === c.name),
  );
  const domain = c.code_domain
    ? snapshot.code_domains.find((d) => d.id === c.code_domain)
    : undefined;
  const key = table.key_columns.includes(c.name);
  return (
    <li ref={ref} className="item" data-open={open}>
      <button type="button" className="item-head" aria-expanded={open} onClick={onToggle}>
        <span>
          <strong>{c.label || c.name}</strong>
          <code>{c.name}</code>
        </span>
        <span className="item-tags">
          {key && <span className="tag key">키</span>}
          {c.partition_key && <span className="tag">파티션</span>}
          {c.excludes_rows_when && <span className="tag warning">제외</span>}
          {links.length > 0 && <span className="tag link">연결 {links.length}</span>}
        </span>
        <ChevronDown size={14} className="item-chevron" aria-hidden="true" />
      </button>
      {open && (
        <div className="item-body">
          <div className="item-edit">
            <ColumnEdit table={table} column={c.name} />
          </div>
          {c.description && <p>{c.description}</p>}
          <dl className="item-facts">
            <div>
              <dt>타입</dt>
              <dd>
                <code>{c.type}</code>
                {c.unit && ` · 단위 ${c.unit}`}
              </dd>
            </div>
            {c.synonyms.length > 0 && (
              <div>
                <dt>이렇게도 부릅니다</dt>
                <dd className="chips">
                  {c.synonyms.map((s) => (
                    <span key={s}>{s}</span>
                  ))}
                </dd>
              </div>
            )}
            {c.excludes_rows_when && (
              <div>
                <dt>집계에서 빼는 행</dt>
                <dd className="exclusion">
                  {c.name} = {c.excludes_rows_when}
                </dd>
              </div>
            )}
            {(domain || c.values.length > 0) && (
              <div>
                <dt>{domain ? '코드와 이름' : '보이는 값'}</dt>
                <dd>
                  <CodeValues column={c} domain={domain} limit={24} />
                </dd>
              </div>
            )}
          </dl>
          {links.length > 0 && (
            <div className="item-refs">
              <h6>이 컬럼으로 이어지는 표</h6>
              {links.map(({ join, child, parent }) => {
                const out = join.child_table === table.id;
                const other = tables.get(out ? join.parent_table : join.child_table);
                return (
                  <button
                    key={`${join.id}:${child}`}
                    type="button"
                    onClick={() => onFocus({ kind: 'join', id: join.id })}
                  >
                    {out ? <ArrowRight size={13} /> : <ArrowLeft size={13} />}
                    {other ? tableTitle(other) : ''}
                    <code>{out ? parent : child}</code>
                  </button>
                );
              })}
            </div>
          )}
          {used.length > 0 && (
            <div className="item-refs">
              <h6>이 컬럼을 쓰는 지표</h6>
              {used.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() =>
                    onFocus({ kind: 'table', id: table.id, tab: 'metrics', item: m.id }, true)
                  }
                >
                  {m.label}
                </button>
              ))}
            </div>
          )}
          {terms.length > 0 && (
            <div className="item-refs learned">
              <h6>대화에서 배운 용어</h6>
              {terms.map((t) => (
                <button
                  key={t.term}
                  type="button"
                  onClick={() => onFocus({ kind: 'list', list: 'terms' })}
                >
                  #{t.term}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </li>
  );
}
