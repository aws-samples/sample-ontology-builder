import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  CircleHelp,
  GitPullRequestArrow,
  Network,
} from 'lucide-react';
import { useState, useId } from 'react';
import { useTranslation } from 'react-i18next';
import { fullKo, percent } from '../../lib/format';
import {
  shown,
  shownLabel,
  shownUnknowns,
  formWords,
  AGGREGATION,
  COLUMN_ROLE,
  TABLE_ROLE,
  columnName,
  denominatorName,
  describeMetric,
  exclusionHeldBack,
  scopeWaits,
  metricUses,
  tableTitle,
  type ColumnKnowledge,
  type JoinKnowledge,
  type KnowledgeSnapshot,
  type MetricKnowledge,
  type TableKnowledge,
} from '../../lib/knowledge';
import { orderedColumns } from '../../lib/knowledge-map';
import { metricProblem } from '../../lib/problems';
import {
  CodeValues,
  Coverage,
  Filter,
  ProposalDiff,
  matches,
  useRevealed,
} from './inspector-parts';
import type { Focus, TableTab } from './knowledge-focus';
import { useDraft } from './DraftContext';
import { ColumnEdit, DraftButton, MetricAddButton, MetricEdit, TableEdit } from './KnowledgeEditor';
import { panelId, TabList, tabId } from '../../components/Tabs';
import { tableGrain } from './table-grain';
import { DataDocuments } from './DataDocuments';

type Go = (focus: Focus, replace?: boolean) => void;

const label = (table: TableKnowledge | undefined, name: string) =>
  shownLabel(table?.columns.find((c) => c.name === name) ?? {}, name);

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
  const { t } = useTranslation('sources');
  const tabsId = useId();
  const metrics = snapshot.metrics.filter((m) => m.table === table.id);
  const joins = snapshot.joins.filter(
    (j) => j.child_table === table.id || j.parent_table === table.id,
  );
  const namedBy = (snapshot.terms ?? []).filter(
    (term) => !term.structure && term.refers.some((r) => r.table === table.id && !r.values?.length),
  );
  // The concepts people defined on its rows (a kind of what it holds): read as a tree in
  // the concepts' list.
  const kinds = (snapshot.terms ?? []).filter(
    (term) =>
      term.structure?.table === table.id ||
      (!term.structure && term.refers.some((r) => r.table === table.id && r.values?.length)),
  );
  const waiting =
    metrics.filter((m) => m.proposed).length +
    table.columns.filter((c) => c.proposed_exclusion).length +
    table.columns.filter(
      (c) => c.proposed_no_value_marker != null && c.value_review_required !== false,
    ).length +
    table.columns.filter(scopeWaits).length;
  const tabs: { tab: TableTab; title: string; count?: number; attention?: boolean }[] = [
    { tab: 'overview', title: t('table.tab.overview'), attention: waiting > 0 },
    {
      tab: 'metrics',
      title: t('table.tab.metrics'),
      count: metrics.filter((m) => m.status === 'valid').length,
    },
    { tab: 'joins', title: t('table.tab.joins'), count: joins.length },
    { tab: 'columns', title: t('table.tab.columns'), count: table.columns.length },
    { tab: 'documents', title: t('table.tab.documents') },
  ];
  const open = (next: TableTab, nextItem?: string) =>
    onFocus({ kind: 'table', id: table.id, tab: next, item: nextItem }, true);
  const openDocument = (id: string) => onFocus({ kind: 'document', id });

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
        {shown(table).description && <p className="inspector-lead">{shown(table).description}</p>}
        {namedBy.length > 0 && (
          <p className="inspector-named">
            {t('table.alsoCalled')}{' '}
            {namedBy.map((term) => (
              <button
                key={term.term}
                type="button"
                onClick={() => onFocus({ kind: 'list', list: 'concepts', words: term.term })}
              >
                #{term.term}
              </button>
            ))}
          </p>
        )}
        {kinds.length > 0 && (
          <p className="inspector-named">
            {t('table.kinds')}{' '}
            {kinds.map((term) => (
              <button
                key={term.term}
                type="button"
                onClick={() => onFocus({ kind: 'list', list: 'concepts', words: term.term })}
              >
                {term.term}
              </button>
            ))}
          </p>
        )}
        {!drilled && (
          <button type="button" className="inspector-drill" onClick={onDrill}>
            <Network size={14} aria-hidden="true" />
            {t('table.drill')}
          </button>
        )}
      </header>

      <TabList
        className="inspector-tabs"
        label={t('table.tabs')}
        idBase={tabsId}
        tabs={tabs.map((each) => each.tab)}
        value={tab}
        onChange={open}
        render={(key) => {
          const each = tabs.find((item) => item.tab === key)!;
          return (
            <>
              {each.title}
              {each.count !== undefined && <span>{each.count}</span>}
              {each.attention && (
                <i className="tab-attention" aria-label={t('table.hasProposals')} />
              )}
            </>
          );
        }}
      />

      <div
        role="tabpanel"
        className="inspector-panel"
        id={panelId(tabsId, tab)}
        aria-labelledby={tabId(tabsId, tab)}
      >
        {tab === 'overview' && <Overview table={table} snapshot={snapshot} />}
        {tab === 'metrics' && (
          <Metrics
            projectId={snapshot.project_id}
            table={table}
            metrics={metrics}
            all={snapshot.metrics}
            item={item}
            onToggle={(id) => open('metrics', id === item ? undefined : id)}
            onOpenDocument={openDocument}
          />
        )}
        {tab === 'documents' && (
          <DataDocuments
            projectId={snapshot.project_id}
            of={{ table: table.id }}
            onOpenDocument={openDocument}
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

function Overview({ table, snapshot }: { table: TableKnowledge; snapshot: KnowledgeSnapshot }) {
  const { t } = useTranslation('sources');
  const grain = tableGrain(table, snapshot);
  const exclusions = table.columns.filter((c) => Boolean(c.excludes_rows_when));
  const proposals = table.columns.filter((c) => Boolean(c.proposed_exclusion));
  const noValue = table.columns.filter(
    (c) => c.value_observations?.length || c.proposed_no_value_marker != null,
  );
  const newest = table.temporal_partition_keys
    .map((k) => table.latest_partition[k])
    .filter(Boolean);
  return (
    <dl className="inspector-facts">
      {table.grain && (
        <div>
          <dt>{t('table.grain')}</dt>
          <dd>
            {grain !== null ? (
              grain
            ) : (
              <details className="grain-original">
                <summary>{t('table.grainOriginal')}</summary>
                <p lang={snapshot.base_language}>{table.grain}</p>
              </details>
            )}
          </dd>
        </div>
      )}
      {table.rows !== null && (
        <div>
          <dt>
            {newest.length ? t('table.oneDay', { day: newest.join(' · ') }) : t('table.rowCount')}
          </dt>
          <dd>{t('table.rows', { rows: fullKo(table.rows) })}</dd>
        </div>
      )}
      <div>
        <dt>{t('table.key')}</dt>
        <dd>
          <span className={`key-state${table.key_verified ? ' verified' : ''}`}>
            {table.key_verified ? (
              <CheckCircle2 size={14} aria-hidden="true" />
            ) : (
              <CircleHelp size={14} aria-hidden="true" />
            )}
            {table.key_columns.length ? table.key_columns.join(' + ') : t('table.none')}
          </span>
          <span className="inspector-note">
            {table.key_verified ? t('table.keyVerified') : t('table.keyUnverified')}
          </span>
        </dd>
      </div>
      {exclusions.length > 0 && (
        <div>
          <dt>{t('table.excluded')}</dt>
          <dd>
            {exclusions.map((c) => (
              <span key={c.name} className="exclusion">
                {shownLabel(c, c.name)} = {c.excludes_rows_when}
                {typeof c.excluded_rows === 'number' && (
                  <small> · {t('table.newestRows', { rows: fullKo(c.excluded_rows) })}</small>
                )}
                {c.exclusion_scope ? (
                  <>
                    <small> · {t(`table.scope.${c.exclusion_scope}`)}</small>
                    <span className="proposal-actions scope-change">
                      <DraftButton
                        change={{
                          kind: 'exclusion.set',
                          table: table.id,
                          column: c.name,
                          value: c.excludes_rows_when ?? null,
                          scope: c.exclusion_scope === 'entity' ? 'row' : 'entity',
                        }}
                        tone="reject"
                      >
                        {t(
                          `table.scopeChange.${c.exclusion_scope === 'entity' ? 'row' : 'entity'}`,
                        )}
                      </DraftButton>
                    </span>
                  </>
                ) : null}
              </span>
            ))}
            <span className="inspector-note">{t('table.exclusionApplied')}</span>
            {exclusions.some((c) => c.exclusion_scope) ? (
              <span className="inspector-note">{t('table.scopeExplained')}</span>
            ) : null}
            {exclusions.filter(scopeWaits).map((c) => (
              <span key={`scope:${c.name}`} className="proposal-actions">
                <span className="inspector-note">
                  {t('table.scopeProposed', {
                    column: shownLabel(c, c.name),
                    scope: t(`table.scope.${c.proposed_exclusion_scope ?? 'row'}`),
                  })}
                  {c.proposed_exclusion_scope_reason ? ` ${c.proposed_exclusion_scope_reason}` : ''}
                </span>
                {(['entity', 'row'] as const).map((scope) => (
                  <DraftButton
                    key={scope}
                    change={{
                      kind: 'exclusion.set',
                      table: table.id,
                      column: c.name,
                      value: c.excludes_rows_when ?? null,
                      scope,
                    }}
                    tone={scope === c.proposed_exclusion_scope ? 'accept' : 'reject'}
                  >
                    {t(`table.scope.${scope}`)}
                  </DraftButton>
                ))}
              </span>
            ))}
          </dd>
        </div>
      )}
      {proposals.length > 0 && (
        <div className="fact-attention">
          <dt>{t('table.proposals')}</dt>
          <dd>
            {proposals.map((c) => (
              <span key={c.name} className="exclusion-proposal">
                {t('table.excludeWhere', {
                  column: shownLabel(c, c.name),
                  value: c.proposed_exclusion ?? '',
                })}
                {typeof c.excluded_rows === 'number' && table.rows ? (
                  <small>
                    {' '}
                    ·{' '}
                    {t('table.newestRowsShare', {
                      rows: fullKo(c.excluded_rows),
                      share: percent(c.excluded_rows / table.rows),
                    })}
                  </small>
                ) : null}
                {c.proposed_exclusion_scope ? (
                  <small>
                    {' '}
                    · {t(`table.scope.${c.proposed_exclusion_scope}`)}
                    {c.proposed_exclusion_scope_reason
                      ? `: ${c.proposed_exclusion_scope_reason}`
                      : ''}
                  </small>
                ) : null}
              </span>
            ))}
            <span className="inspector-note">
              {t('table.exclusionHeld')} {exclusionHeldBack(table)}
            </span>
            {proposals.map((c) => (
              <span key={`decide:${c.name}`} className="proposal-actions">
                <DraftButton
                  change={{
                    kind: 'exclusion.set',
                    table: table.id,
                    column: c.name,
                    value: c.proposed_exclusion ?? null,
                    ...(c.proposed_exclusion_scope ? { scope: c.proposed_exclusion_scope } : {}),
                  }}
                  tone="accept"
                >
                  {t('table.applyRule', { column: shownLabel(c, c.name) })}
                </DraftButton>
                <DraftButton
                  change={{ kind: 'exclusion.reject', table: table.id, column: c.name }}
                  tone="reject"
                >
                  {t('table.reject')}
                </DraftButton>
              </span>
            ))}
          </dd>
        </div>
      )}
      {noValue.length > 0 && <NoValueProposals table={table} columns={noValue} />}
      {!!table.proposed_row_identities?.length && (
        <div className="fact-attention">
          <dt>{t('table.identityReview')}</dt>
          <dd>
            <span className="inspector-note">{t('table.identityReviewHint')}</span>
            {table.proposed_row_identities.map((identity) => (
              <span className="proposal-actions" key={`${identity.column}:${identity.marker}`}>
                <span>
                  <code>{identity.column}</code> = {JSON.stringify(identity.marker)} →{' '}
                  <code>{identity.instead}</code>
                </span>
                <DraftButton
                  change={{
                    kind: 'row_identity.add',
                    table: table.id,
                    column: identity.column,
                    marker: identity.marker,
                    instead: identity.instead,
                  }}
                >
                  {t('table.identityApprove')}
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
  projectId,
  table,
  metrics,
  all,
  item,
  onToggle,
  onOpenDocument,
}: {
  projectId: string;
  table: TableKnowledge;
  metrics: MetricKnowledge[];
  /** Every metric, for the ones a ratio is divided by. */
  all: MetricKnowledge[];
  item?: string;
  onToggle: (id: string) => void;
  onOpenDocument: (id: string) => void;
}) {
  const { t } = useTranslation('sources');
  const [words, setWords] = useState('');
  if (!metrics.length) return <p className="inspector-note">{t('table.noMetrics')}</p>;
  const shown = metrics.filter((m) =>
    matches(words, m.label, m.name, ...m.synonyms, ...formWords(m)),
  );
  return (
    <>
      <div className="item-list-tools">
        <MetricAddButton table={table} />
      </div>
      {metrics.length > 6 && (
        <Filter value={words} placeholder={t('table.findMetric')} onChange={setWords} />
      )}
      <ul className="item-list">
        {shown.map((metric) => (
          <MetricItem
            key={metric.id}
            projectId={projectId}
            metric={metric}
            table={table}
            all={all}
            open={item === metric.id}
            onToggle={() => onToggle(metric.id)}
            onOpenDocument={onOpenDocument}
          />
        ))}
      </ul>
    </>
  );
}

function MetricItem({
  projectId,
  metric,
  table,
  all,
  open,
  onToggle,
  onOpenDocument,
}: {
  projectId: string;
  metric: MetricKnowledge;
  table: TableKnowledge;
  all: MetricKnowledge[];
  open: boolean;
  onToggle: () => void;
  onOpenDocument: (id: string) => void;
}) {
  const { t } = useTranslation('sources');
  const ref = useRevealed<HTMLLIElement>(open);
  const column = (name: string | null) => (name ? columnName(table, name) : '—');
  return (
    <li ref={ref} className="item" data-status={metric.status} data-open={open}>
      <button type="button" className="item-head" aria-expanded={open} onClick={onToggle}>
        <span>
          <strong>{shownLabel(metric, metric.name)}</strong>
          <small>{describeMetric(metric, table, all)}</small>
        </span>
        {metric.proposed && (
          <GitPullRequestArrow size={14} className="item-flag" aria-label={t('table.proposal')} />
        )}
        <ChevronDown size={14} className="item-chevron" aria-hidden="true" />
      </button>
      {open && (
        <div className="item-body">
          {shown(metric).description && <p>{shown(metric).description}</p>}
          <dl className="item-facts">
            <div>
              <dt>{t('table.computes')}</dt>
              <dd>
                {metric.aggregation === 'count' && !metric.target_column
                  ? t('table.rowCount')
                  : `${column(metric.target_column)} ${AGGREGATION[metric.aggregation]}`}
              </dd>
            </div>
            {metric.divide_by && (
              <div>
                <dt>{t('table.dividedBy')}</dt>
                <dd>{denominatorName(metric.divide_by, all)}</dd>
              </div>
            )}
            {metric.filters.length > 0 && (
              <div>
                <dt>{t('table.conditions')}</dt>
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
              <dt>{t('table.timeColumn')}</dt>
              <dd>{column(metric.time_column)}</dd>
            </div>
            {shown(metric).synonyms.length > 0 && (
              <div>
                <dt>{t('table.alsoAsked')}</dt>
                <dd className="chips">
                  {shown(metric).synonyms.map((s) => (
                    <span key={s}>{s}</span>
                  ))}
                </dd>
              </div>
            )}
          </dl>
          {metric.unknowns.length > 0 && (
            <p className="inspector-note">
              {t('table.unknowns', { list: shownUnknowns(metric).join(', ') })}
            </p>
          )}
          {metric.status === 'invalid' && (
            <p className="metric-problem">
              {t('table.unused', { list: metric.problems.map(metricProblem).join(', ') })}
            </p>
          )}
          {metric.status === 'valid' && (metric.problems?.length ?? 0) > 0 && (
            <p className="metric-problem">{metric.problems.map(metricProblem).join(', ')}</p>
          )}
          {metric.status === 'valid' && metric.unverified && (
            <p className="inspector-note">{t('table.unverified', { reason: metric.unverified })}</p>
          )}
          {metric.proposed && (
            <ProposalDiff metric={metric} table={table} metrics={all} projectId={projectId} />
          )}
          {metric.status === 'valid' && !metric.proposed && (
            <section className="metric-documents" aria-label={t('dataDocuments.metricTitle')}>
              <h5>{t('dataDocuments.metricTitle')}</h5>
              <DataDocuments
                projectId={projectId}
                of={{ metric: metric.id }}
                onOpenDocument={onOpenDocument}
              />
            </section>
          )}
          <div className="item-edit">
            {metric.proposed && (
              <>
                <DraftButton change={{ kind: 'proposal.accept', metric: metric.id }} tone="accept">
                  {t('table.acceptProposal')}
                </DraftButton>
                <DraftButton change={{ kind: 'proposal.reject', metric: metric.id }} tone="reject">
                  {t('table.keepDefinition')}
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
  const { t } = useTranslation('sources');
  if (!joins.length) return <p className="inspector-note">{t('table.noJoins')}</p>;
  const groups = [
    {
      title: t('table.pointsTo'),
      caption: t('table.pointsToCaption'),
      list: joins.filter((j) => j.child_table === table.id),
      out: true,
    },
    {
      title: t('table.pointedBy'),
      caption: t('table.pointedByCaption'),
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
  const { t } = useTranslation('sources');
  const [words, setWords] = useState('');
  const shown = orderedColumns(table).filter(
    (c) =>
      c.name === item ||
      matches(words, c.label, c.name, c.description, ...c.synonyms, ...formWords(c)),
  );
  const groups = new Map<string, ColumnKnowledge[]>();
  for (const c of shown) groups.set(c.role, [...(groups.get(c.role) ?? []), c]);
  return (
    <>
      <Filter value={words} placeholder={t('table.findColumn')} onChange={setWords} />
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
  const { t } = useTranslation('sources');
  const ref = useRevealed<HTMLLIElement>(open);
  const links = joins.flatMap((join) =>
    join.pairs
      .filter(([child, parent]) =>
        join.child_table === table.id ? child === c.name : parent === c.name,
      )
      .map(([child, parent]) => ({ join, child, parent })),
  );
  const used = metrics.filter((m) => metricUses(m, c.name));
  const terms = (snapshot.terms ?? []).filter((term) =>
    term.refers.some((r) => r.table === table.id && r.column === c.name),
  );
  const domain = c.code_domain
    ? snapshot.code_domains.find((d) => d.id === c.code_domain)
    : undefined;
  const key = table.key_columns.includes(c.name);
  return (
    <li ref={ref} className="item" data-open={open}>
      <button type="button" className="item-head" aria-expanded={open} onClick={onToggle}>
        <span>
          <strong>{shownLabel(c, c.name)}</strong>
          <code>{c.name}</code>
        </span>
        <span className="item-tags">
          {key && <span className="tag key">{t('table.tagKey')}</span>}
          {c.partition_key && <span className="tag">{t('detail.partition')}</span>}
          {c.excludes_rows_when && <span className="tag warning">{t('table.tagExcluded')}</span>}
          {links.length > 0 && (
            <span className="tag link">{t('table.tagLinks', { count: links.length })}</span>
          )}
        </span>
        <ChevronDown size={14} className="item-chevron" aria-hidden="true" />
      </button>
      {open && (
        <div className="item-body">
          <div className="item-edit">
            <ColumnEdit table={table} column={c.name} />
          </div>
          {shown(c).description && <p>{shown(c).description}</p>}
          <dl className="item-facts">
            <div>
              <dt>{t('detail.type')}</dt>
              <dd>
                <code>{c.type}</code>
                {c.unit && ` · ${t('table.unit', { unit: c.unit })}`}
              </dd>
            </div>
            {shown(c).synonyms.length > 0 && (
              <div>
                <dt>{t('table.alsoCalled')}</dt>
                <dd className="chips">
                  {shown(c).synonyms.map((s) => (
                    <span key={s}>{s}</span>
                  ))}
                </dd>
              </div>
            )}
            {c.excludes_rows_when && (
              <div>
                <dt>{t('table.excluded')}</dt>
                <dd className="exclusion">
                  {c.name} = {c.excludes_rows_when}
                </dd>
              </div>
            )}
            {(domain || c.values.length > 0) && (
              <div>
                <dt>{domain ? t('table.codesAndNames') : t('table.seenValues')}</dt>
                <dd>
                  <CodeValues column={c} domain={domain} limit={24} />
                </dd>
              </div>
            )}
          </dl>
          {links.length > 0 && (
            <div className="item-refs">
              <h6>{t('table.linkedTables')}</h6>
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
              <h6>{t('table.usedBy')}</h6>
              {used.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() =>
                    onFocus({ kind: 'table', id: table.id, tab: 'metrics', item: m.id }, true)
                  }
                >
                  {shownLabel(m, m.name)}
                </button>
              ))}
            </div>
          )}
          {terms.length > 0 && (
            <div className="item-refs learned">
              <h6>{t('table.learnedTerms')}</h6>
              {terms.map((term) => (
                <button
                  key={term.term}
                  type="button"
                  onClick={() => onFocus({ kind: 'list', list: 'concepts', words: term.term })}
                >
                  #{term.term}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </li>
  );
}

/**
 * The no-value markers the analysis measured on a table, as one line until opened: then
 * one row each (its column, the value, how much of the sample it is), picked with a box,
 * and one confirm and one reject for those picked. Nothing applies until confirmed.
 */
function NoValueProposals({
  table,
  columns,
}: {
  table: TableKnowledge;
  columns: ColumnKnowledge[];
}) {
  const { t } = useTranslation('sources');
  const draft = useDraft();
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(() => new Set(columns.map((c) => c.name)));
  const marker = (c: ColumnKnowledge) =>
    c.proposed_no_value_marker ?? c.value_observations?.[0]?.value ?? '';
  const share = (c: ColumnKnowledge) =>
    c.proposed_no_value_share ?? c.value_observations?.find((o) => o.value === marker(c))?.share;
  const queued = (c: ColumnKnowledge) =>
    draft?.changes.some(
      (x) =>
        x.kind === 'column.update' &&
        x.table === table.id &&
        x.column === c.name &&
        ('no_value_marker' in x || 'declined_no_value_marker' in x || 'value_decision' in x),
    ) ?? false;
  const choosable = columns.filter((c) => !queued(c));
  const chosen = choosable.filter((c) => picked.has(c.name));
  const keepAsCode = () => {
    const rule = crypto.randomUUID();
    for (const c of chosen) {
      const resolved = c.value_resolutions?.find((r) => r.value === marker(c));
      if (!resolved) continue;
      draft?.add({
        kind: 'column.update',
        table: table.id,
        column: c.name,
        value_decision: {
          project_id: draft?.projectId ?? '',
          value: marker(c),
          meaning: 'valid_code',
          basis: resolved.basis,
          rule_id: `${rule}:${c.type}`,
          members: chosen
            .filter((item) => item.type === c.type)
            .map((item) => `${table.id}.${item.name}`),
          evidence: c.source_description ?? '',
        },
      });
    }
  };
  const decide = (accept: boolean) => {
    for (const c of chosen) {
      draft?.add({
        kind: 'column.update',
        table: table.id,
        column: c.name,
        ...(accept ? { no_value_marker: marker(c) } : { declined_no_value_marker: marker(c) }),
      });
    }
  };
  const toggle = (name: string) =>
    setPicked((now) => {
      const next = new Set(now);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  return (
    <div
      className={
        columns.some((c) => c.value_review_required !== false)
          ? 'fact-attention'
          : 'fact-observation'
      }
    >
      <dt>{t('table.noValueProposals')}</dt>
      <dd>
        <button
          type="button"
          className="novalue-summary"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
        >
          <span>{t('table.noValueCount', { count: columns.length })}</span>
          <small>{open ? t('table.noValueFold') : t('table.noValueReview')}</small>
          <ChevronDown size={14} aria-hidden="true" />
        </button>
        {open && (
          <div className="novalue-list">
            <ul>
              {columns.map((c) => {
                const done = queued(c);
                return (
                  <li key={c.name} data-done={done || undefined}>
                    <label>
                      <input
                        type="checkbox"
                        disabled={done || !draft}
                        checked={done || picked.has(c.name)}
                        onChange={() => toggle(c.name)}
                      />
                      <span className="novalue-column">{shownLabel(c, c.name)}</span>
                      <code>&quot;{marker(c)}&quot;</code>
                      {c.value_resolutions?.find((r) => r.value === marker(c)) && (
                        <small>
                          {t(
                            `table.valueState.${c.value_resolutions.find((r) => r.value === marker(c))!.state}`,
                          )}
                        </small>
                      )}
                      {typeof share(c) === 'number' && <small>{percent(share(c) ?? 0)}</small>}
                      {done && <small className="novalue-queued">{t('table.noValueQueued')}</small>}
                    </label>
                  </li>
                );
              })}
            </ul>
            {draft && choosable.length > 0 && (
              <div className="novalue-actions">
                <button
                  type="button"
                  className="draft-button"
                  disabled={!chosen.length || chosen.some((c) => !c.value_resolutions?.length)}
                  onClick={keepAsCode}
                >
                  {t('table.keepAsCode', { count: chosen.length })}
                </button>
                <button
                  type="button"
                  className="draft-button accept"
                  disabled={!chosen.length}
                  onClick={() => decide(true)}
                >
                  {t('table.noValueConfirm', { count: chosen.length })}
                </button>
                <button
                  type="button"
                  className="draft-button reject"
                  disabled={!chosen.length}
                  onClick={() => decide(false)}
                >
                  {t('table.noValueReject', { count: chosen.length })}
                </button>
              </div>
            )}
            <span className="inspector-note">{t('table.noValueHeld')}</span>
          </div>
        )}
      </dd>
    </div>
  );
}
