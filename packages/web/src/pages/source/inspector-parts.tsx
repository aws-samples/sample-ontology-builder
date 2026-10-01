import { Search } from 'lucide-react';
import { useProposingAnalysis } from './AnalysisProgress';
import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import {
  describeMetric,
  metricDifferences,
  type CodeDomain,
  type ColumnKnowledge,
  type MetricKnowledge,
  type TableKnowledge,
} from '../../lib/knowledge';
import { scrollMotion } from '../../components/motion';

/** Scrolls the opened item into view when something else (the map, a list) opened it. */
export function useRevealed<T extends HTMLElement>(open: boolean) {
  const ref = useRef<T>(null);
  useEffect(() => {
    if (open) ref.current?.scrollIntoView({ block: 'nearest', behavior: scrollMotion() });
  }, [open]);
  return ref;
}

export function Filter({
  value,
  placeholder,
  onChange,
}: {
  value: string;
  placeholder: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="inspector-filter">
      <Search size={14} aria-hidden="true" />
      <input
        type="search"
        aria-label={placeholder}
        placeholder={placeholder}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

/** Whether any of the texts contains what was typed; nothing typed matches everything. */
export function matches(words: string, ...texts: (string | null | undefined)[]): boolean {
  const typed = words.trim().toLocaleLowerCase(locale());
  return !typed || texts.join(' ').toLocaleLowerCase(locale()).includes(typed);
}

export function CodeValues({
  column,
  domain,
  limit = 8,
}: {
  column?: ColumnKnowledge;
  domain: CodeDomain | undefined;
  limit?: number;
}) {
  const all = domain
    ? Object.entries(domain.values)
    : (column?.values ?? []).map((v) => [v, ''] as const);
  if (!all.length) return null;
  return (
    <span className="code-values">
      {all.slice(0, limit).map(([code, name]) => (
        <span key={code} className="code-chip" title={name || undefined}>
          {code}
          {name && name !== code && <small>{name}</small>}
        </span>
      ))}
      {all.length > limit && <span className="code-more">+{all.length - limit}</span>}
    </span>
  );
}

/** How many rows found their partner, as a bar and a number. */
export function Coverage({ share, partial }: { share: number | null; partial: boolean }) {
  const { t } = useTranslation('concepts');
  if (share === null) return <span className="coverage">{t('parts.noMeasure')}</span>;
  return (
    <span className="coverage" data-partial={partial}>
      <span className="coverage-bar" aria-hidden="true">
        <span style={{ width: `${Math.round(share * 100)}%` }} />
      </span>
      {Math.round(share * 100)}%
    </span>
  );
}

/** Which analysis made a proposal, and when. */
export function ProposalOrigin({
  projectId,
  sourceId,
  runId,
}: {
  projectId: string;
  sourceId: string;
  runId: string | null;
}) {
  const { t } = useTranslation('concepts');
  const run = useProposingAnalysis(projectId, sourceId, runId).data;
  if (!run) {
    return runId ? <p className="proposal-origin">{t('parts.originRun', { run: runId })}</p> : null;
  }
  const date = new Intl.DateTimeFormat(locale(), {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(new Date(run.started_at));
  return (
    <p className="proposal-origin" title={run.id}>
      {run.knowledge_version !== null
        ? t('parts.originApplied', { date, version: run.knowledge_version })
        : t('parts.origin', { date })}
    </p>
  );
}

/** A proposed metric definition beside the one in use: only the parts that change. */
export function ProposalDiff({
  metric,
  table,
  metrics,
  projectId,
  compact = false,
}: {
  metric: MetricKnowledge;
  table: TableKnowledge | undefined;
  /** Every metric, for the ones a ratio is divided by. */
  metrics?: MetricKnowledge[];
  /** Given, the proposal says which analysis it came from. */
  projectId?: string;
  /** A line for each part that changes, "now → proposed", instead of a table. */
  compact?: boolean;
}) {
  const { t } = useTranslation('concepts');
  const proposed = metric.proposed!;
  const differences = metricDifferences(metric, proposed, table, metrics);
  const described = proposed.description && proposed.description !== metric.description;
  if (compact) {
    const now = describeMetric(metric, table, metrics);
    return (
      <div className="proposal-diff" data-compact="">
        <p className="proposal-now" title={now}>
          <span>{t('parts.now')}</span>
          {now}
        </p>
        <dl className="proposal-diff-lines">
          {differences.map((d) => (
            <div key={d.what}>
              <dt>{d.what}</dt>
              <dd>
                <span className="visually-hidden">{t('parts.current')}: </span>
                <span className="proposal-was">{d.now}</span>
                <span aria-hidden="true"> → </span>
                <span className="visually-hidden">, {t('parts.proposed')}: </span>
                <strong>{d.proposed}</strong>
              </dd>
            </div>
          ))}
        </dl>
        {described && (
          <p className="inspector-note proposal-said" title={proposed.description}>
            {t('parts.description', { description: proposed.description })}
          </p>
        )}
      </div>
    );
  }
  return (
    <div className="proposal-diff">
      {projectId && table && (
        <ProposalOrigin
          projectId={projectId}
          sourceId={table.source_id}
          runId={metric.proposed_by ?? null}
        />
      )}
      <p className="proposal-now">
        <span>{t('parts.now')}</span>
        {describeMetric(metric, table, metrics)}
      </p>
      <table className="proposal-changes-table">
        <thead>
          <tr>
            <th scope="col">{t('parts.changes')}</th>
            <th scope="col">{t('parts.current')}</th>
            <th scope="col">{t('parts.proposed')}</th>
          </tr>
        </thead>
        <tbody>
          {differences.map((d) => (
            <tr key={d.what}>
              <th scope="row">{d.what}</th>
              <td>{d.now}</td>
              <td>{d.proposed}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {described && (
        <p className="inspector-note">
          {t('parts.description', { description: proposed.description })}
        </p>
      )}
    </div>
  );
}
