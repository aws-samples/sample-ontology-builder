import { ArrowLeft, ArrowRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import {
  describeMetric,
  shown,
  shownLabel,
  tableOwnTitle,
  tableTitle,
  type JoinKnowledge,
  type MetricKnowledge,
  type TableKnowledge,
} from '../../lib/knowledge';
import { Coverage } from './inspector-parts';

const columnLabel = (table: TableKnowledge | undefined, name: string) =>
  shownLabel(table?.columns.find((c) => c.name === name) ?? {}, name);

/** The metrics the knowledge defines on a table, each with what it computes. */
export function TableMetrics({
  table,
  metrics,
}: {
  table: TableKnowledge;
  /** Every metric of the knowledge, for the ones a ratio is divided by. */
  metrics: MetricKnowledge[];
}) {
  const { t } = useTranslation('sources');
  const own = metrics.filter((m) => m.table === table.id && m.status === 'valid');
  if (!own.length) return <p className="inspector-note">{t('table.noMetrics')}</p>;
  return (
    <ul className="explorer-facts" aria-label={t('explore.tab.metrics')}>
      {own.map((metric) => (
        <li key={metric.id}>
          <strong>{shownLabel(metric, metric.name)}</strong>
          <small>{describeMetric(metric, table, metrics)}</small>
          {shown(metric).description && <p>{shown(metric).description}</p>}
        </li>
      ))}
    </ul>
  );
}

/**
 * The tables a table is joined to, as the knowledge measured them: the ones it points to
 * and the ones that point to it, by which columns, and how many of its rows find their
 * match. One of this source opens in its place; one of another source is named only.
 */
export function TableJoins({
  table,
  joins,
  tables,
  onOpen,
}: {
  table: TableKnowledge;
  joins: JoinKnowledge[];
  tables: Map<string, TableKnowledge>;
  onOpen: (other: TableKnowledge) => void;
}) {
  const { t } = useTranslation('sources');
  const own = joins.filter((j) => j.child_table === table.id || j.parent_table === table.id);
  if (!own.length) return <p className="inspector-note">{t('table.noJoins')}</p>;
  const groups = [
    {
      key: 'out',
      title: t('table.pointsTo'),
      caption: t('table.pointsToCaption'),
      list: own.filter((j) => j.child_table === table.id),
    },
    {
      key: 'in',
      title: t('table.pointedBy'),
      caption: t('table.pointedByCaption'),
      list: own.filter((j) => j.parent_table === table.id && j.child_table !== table.id),
    },
  ].filter((g) => g.list.length);
  return (
    <>
      {groups.map((group) => (
        <section key={group.key} className="explorer-column-group">
          <h5>
            {group.title} <span>{group.list.length}</span>
          </h5>
          <p className="inspector-note">{group.caption}</p>
          <ul className="explorer-facts" aria-label={group.title}>
            {group.list.map((join) => {
              const out = group.key === 'out';
              const other = tables.get(out ? join.parent_table : join.child_table);
              const child = tables.get(join.child_table);
              const parent = tables.get(join.parent_table);
              const Arrow = out ? ArrowRight : ArrowLeft;
              const here = other?.source_id === table.source_id;
              const name = other ? (here ? tableOwnTitle(other) : tableTitle(other)) : '';
              const body = (
                <>
                  <Arrow size={14} className="explorer-fact-icon" aria-hidden="true" />
                  <span className="explorer-fact-text">
                    <strong>{name || (out ? join.parent_table : join.child_table)}</strong>
                    {join.pairs.map(([c, p]) => (
                      <small key={c} title={`${join.child_table}.${c} = ${join.parent_table}.${p}`}>
                        {columnLabel(child, c)} → {columnLabel(parent, p)}
                      </small>
                    ))}
                    {join.parent_conditions.length > 0 && (
                      <code className="join-scope">
                        {join.parent_conditions.map(([, v]) => v).join(' · ')}
                      </code>
                    )}
                    {other && !here && <em>{t('explore.elsewhere')}</em>}
                  </span>
                  <Coverage share={join.coverage} partial={!join.inner_safe} />
                </>
              );
              return (
                <li key={join.id}>
                  {other && here ? (
                    <button
                      type="button"
                      className="explorer-fact-row"
                      onClick={() => onOpen(other)}
                    >
                      {body}
                    </button>
                  ) : (
                    <div className="explorer-fact-row">{body}</div>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </>
  );
}
