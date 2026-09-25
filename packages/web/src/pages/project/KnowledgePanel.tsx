import { ArrowRight, ArrowUpRight, Braces, Database, FileText, GitBranch } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import i18n, { locale } from '../../i18n';
import { runProgress, type AnalysisRun } from '../../lib/analyses';
import { conceptGraph } from '../../lib/concept-graph';
import {
  overlapping,
  proposalsOf,
  reachedNodes,
  type ChangeSet,
  type KnowledgeSnapshot,
  type KnowledgeVersion,
  type Reached,
} from '../../lib/knowledge';
import type { View } from '../source/knowledge-focus';
import { conceptsToReview } from '../source/KnowledgeLists';
import { MiniGraph } from './MiniGraph';
import { useSteward } from './StewardDock';

/** The kinds of source: where the knowledge comes from. */
export type SourceKind = 'databases' | 'documents' | 'apis';

export type SourceSummary = {
  kind: SourceKind;
  icon: LucideIcon;
  title: string;
  caption: string;
  /** Undefined while loading; null when the feature is not available yet. */
  value: number | null | undefined;
};

export function summaries(
  databaseCount: number | undefined,
  documents: number | undefined,
): SourceSummary[] {
  return [
    {
      kind: 'databases',
      icon: Database,
      title: i18n.t('project:sources.databases'),
      caption: i18n.t('project:sources.databasesCaption'),
      value: databaseCount,
    },
    {
      kind: 'documents',
      icon: FileText,
      title: i18n.t('project:sources.documents'),
      caption: i18n.t('project:sources.documentsCaption'),
      value: documents,
    },
    {
      kind: 'apis',
      icon: Braces,
      title: 'API',
      caption: i18n.t('project:sources.apisCaption'),
      value: null,
    },
  ];
}

export function displayValue(value: SourceSummary['value']) {
  return value === undefined ? '···' : value === null ? '—' : value.toLocaleString(locale());
}

/** Checked metrics per version, as a small line. */
/** Checked metrics per version, as a small line; each version opens what it changed. */
function Growth({
  versions,
  onPick,
}: {
  versions: KnowledgeVersion[];
  onPick: (version: number) => void;
}) {
  const { t } = useTranslation('project');
  const points = [...versions].sort((a, b) => a.version - b.version);
  if (points.length < 2) return null;
  const values = points.map((v) => v.valid_metrics);
  const max = Math.max(...values, 1);
  const min = Math.min(...values);
  const width = 200;
  const height = 34;
  const x = (i: number) => (i / (points.length - 1)) * width;
  const y = (v: number) => height - 3 - ((v - min) / Math.max(max - min, 1)) * (height - 6);
  const line = values.map((v, i) => `${i ? 'L' : 'M'} ${x(i).toFixed(1)} ${y(v).toFixed(1)}`);
  const last = points[points.length - 1];
  return (
    <div className="knowledge-growth">
      <div className="knowledge-section-title">
        <span>{t('panel.growth')}</span>
        <small>{t('panel.growthLast', { version: last.version, count: last.valid_metrics })}</small>
      </div>
      <div className="knowledge-growth-chart">
        <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden="true">
          <path d={`${line.join(' ')} L ${width} ${height} L 0 ${height} Z`} className="area" />
          <path d={line.join(' ')} className="line" />
        </svg>
        {points.map((v, i) => (
          <button
            key={v.version}
            type="button"
            className="knowledge-growth-point"
            style={{ left: `${(x(i) / width) * 100}%`, top: `${(y(values[i]) / height) * 100}%` }}
            aria-label={t('panel.growthPoint', { version: v.version, count: v.valid_metrics })}
            title={t('panel.growthPoint', { version: v.version, count: v.valid_metrics })}
            onClick={() => onPick(v.version)}
          />
        ))}
      </div>
    </div>
  );
}

/**
 * What the project knows, at a glance: the knowledge graph in miniature, where it
 * comes from (the sources, opened as their own list), what waits for a person, and how
 * it grew.
 */
export function KnowledgePanel({
  snapshot,
  changes,
  versions,
  sources,
  running = [],
  recent = [],
  onOpenKnowledge,
  onOpenSources,
  passedOn = 0,
  onOpenPassedOn,
}: {
  snapshot: KnowledgeSnapshot | undefined;
  changes: ChangeSet[];
  versions: KnowledgeVersion[];
  sources: SourceSummary[];
  /** Analyses in progress. */
  running?: AnalysisRun[];
  /** What the knowledge gained lately. */
  recent?: Reached[];
  /** Opens the knowledge graph, on a concept or a list, or on a version, when given. */
  onOpenKnowledge: (initial?: View, version?: number) => void;
  /** Opens the sources, on one kind when given. */
  onOpenSources: (kind: SourceKind | undefined, origin: DOMRect) => void;
  /** Questions the QuerySpec passed on to a later path, for those who improve it. */
  passedOn?: number;
  onOpenPassedOn?: () => void;
}) {
  const { t } = useTranslation('project');
  const openSteward = useSteward();
  const graph = snapshot ? conceptGraph(snapshot, snapshot.tables) : undefined;
  const pending = changes.filter((c) => c.status === 'pending').length;
  // Counted as the knowledge graph counts them, so the numbers agree where both show.
  const proposals = snapshot ? proposalsOf(snapshot.tables, snapshot.metrics).length : 0;
  const doubted =
    snapshot && graph
      ? conceptsToReview({
          snapshot,
          tables: snapshot.tables,
          joins: snapshot.joins,
          metrics: snapshot.metrics,
          concepts: graph,
          documents: [],
          pending: [],
        }).length
      : 0;
  const repeated = overlapping(changes.filter((c) => c.status === 'pending')).length;
  const lit = snapshot ? reachedNodes(recent, snapshot) : undefined;
  const gained = (['concept', 'relation_type', 'metric', 'term'] as const)
    .map((kind) => ({
      kind,
      count: recent.filter((r) => r.kind === kind && r.how === 'added').length,
    }))
    .filter((g) => g.count > 0);
  const review = [
    { label: t('panel.pendingChanges'), count: pending, list: 'proposals' as const },
    { label: t('panel.changedMetrics'), count: proposals, list: 'proposals' as const },
    { label: t('panel.doubtedConcepts'), count: doubted, list: 'reviews' as const },
  ].filter((r) => r.count > 0);

  return (
    <aside className="sources-panel knowledge-panel" aria-label={t('panel.knowledge')}>
      <button type="button" className="sources-panel-heading" onClick={() => onOpenKnowledge()}>
        <span className="sources-symbol" aria-hidden="true">
          <GitBranch size={21} />
        </span>
        <span>
          <strong>{t('panel.knowledge')}</strong>
          <small>{t('panel.knowledgeCaption')}</small>
        </span>
        <ArrowUpRight size={17} aria-hidden="true" />
      </button>

      {snapshot?.tables.length ? (
        <button
          type="button"
          className="sources-panel-preview"
          aria-label={t('panel.openGraph')}
          onClick={() => onOpenKnowledge()}
        >
          <MiniGraph snapshot={snapshot} recent={lit} />
          <span>
            {t('panel.counts', {
              concepts: graph?.concepts.length ?? 0,
              metrics: snapshot.metrics.filter((m) => m.status === 'valid').length,
              terms: snapshot.terms?.length ?? 0,
            })}
          </span>
        </button>
      ) : (
        <div className="sources-panel-preview" aria-hidden="true">
          <GitBranch size={24} />
          <span>{t('panel.graphLater')}</span>
        </div>
      )}

      {gained.length > 0 && (
        <button type="button" className="knowledge-recent" onClick={() => onOpenKnowledge()}>
          <span className="knowledge-recent-dot" aria-hidden="true" />
          {t('panel.recent')}{' '}
          {gained.map((g) => t(`panel.recentKind.${g.kind}`, { count: g.count })).join(' · ')}
        </button>
      )}

      {running.length > 0 && (
        <button
          type="button"
          className="sources-panel-activity"
          onClick={(event) =>
            onOpenSources('databases', event.currentTarget.getBoundingClientRect())
          }
        >
          <span className="activity-dot" aria-hidden="true" />
          {t('panel.analyzing', { progress: runProgress(running[0]) })}
          {running.length > 1 && t('panel.andMore', { count: running.length - 1 })}
        </button>
      )}

      <button
        type="button"
        className="knowledge-sources"
        aria-label={t('panel.openSources')}
        onClick={(event) => onOpenSources(undefined, event.currentTarget.getBoundingClientRect())}
      >
        <span className="knowledge-sources-title">
          {t('panel.sources')}
          <ArrowRight size={15} aria-hidden="true" />
        </span>
        <span className="knowledge-sources-counts">
          {sources.map((s) => (
            <span key={s.kind}>
              <s.icon size={13} aria-hidden="true" />
              {s.title} <strong>{displayValue(s.value)}</strong>
            </span>
          ))}
        </span>
      </button>
      {(review.length > 0 || repeated > 0 || passedOn > 0) && (
        <section className="knowledge-review" aria-label={t('panel.toCheck')}>
          <div className="knowledge-section-title">
            <span>{t('panel.toCheck')}</span>
          </div>
          {repeated > 0 && (
            <button
              type="button"
              className="knowledge-review-row"
              onClick={() => openSteward({ seed: t('panel.repeatedSeed') })}
            >
              <span>{t('panel.repeated')}</span>
              <strong>{repeated}</strong>
            </button>
          )}
          {passedOn > 0 && onOpenPassedOn && (
            <button type="button" className="knowledge-review-row" onClick={onOpenPassedOn}>
              <span>{t('panel.passedOn')}</span>
              <strong>{passedOn}</strong>
            </button>
          )}
          {review.map((r) => (
            <button
              key={r.label}
              type="button"
              className="knowledge-review-row"
              onClick={() =>
                onOpenKnowledge({ focus: { kind: 'list', list: r.list }, drill: null })
              }
            >
              <span>{r.label}</span>
              <strong>{r.count}</strong>
            </button>
          ))}
        </section>
      )}

      <Growth versions={versions} onPick={(version) => onOpenKnowledge(undefined, version)} />
    </aside>
  );
}
