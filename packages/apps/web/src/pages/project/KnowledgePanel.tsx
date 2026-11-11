import {
  ArrowRight,
  ArrowUpRight,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Database,
  FileText,
  GitBranch,
  TrendingUp,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { TFunction } from 'i18next';
import { useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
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
import { useSpecular } from '../../components/Glass';
import { TracedGraphGlance } from './GraphGlance';
import { GrowthStrands } from './GrowthStrands';
import './deck.css';
import type { SourceGraphPage } from '../../lib/source-knowledge';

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
  t: TFunction<'project'>,
): SourceSummary[] {
  return [
    {
      kind: 'databases',
      icon: Database,
      title: t('sources.databases'),
      caption: t('sources.databasesCaption'),
      value: databaseCount,
    },
    {
      kind: 'documents',
      icon: FileText,
      title: t('sources.documents'),
      caption: t('sources.documentsCaption'),
      value: documents,
    },
  ];
}

const NO_REACHED: Reached[] = [];

/** The same visual anchor for each card in the knowledge deck. */
function DeckSymbol({ icon: Icon }: { icon: LucideIcon }) {
  return (
    <span className="deck-symbol" aria-hidden="true">
      <Icon size={18} />
    </span>
  );
}

/** A count said large, with what it counts beneath. */
function Figure({ value, label }: { value: number | undefined; label: string }) {
  return (
    <span className="deck-figure">
      <strong>{displayValue(value)}</strong>
      <small title={label}>{label}</small>
    </span>
  );
}

export function displayValue(value: SourceSummary['value']) {
  return value === undefined ? '···' : value === null ? '—' : value.toLocaleString(locale());
}

/**
 * What the project knows, at a glance: the knowledge graph in miniature, where it
 * comes from (the sources, opened as their own list), what waits for a person, and how
 * it grew.
 */
export function KnowledgePanel({
  sourceKnowledge,
  decisions,
  onOpenDecision,
  decisionsLoading = false,
  loading = false,
  snapshot,
  changes,
  versions,
  sources,
  running = [],
  recent = NO_REACHED,
  onOpenKnowledge,
  onOpenSources,
  passedOn = 0,
  onOpenPassedOn,
  onOpenPending,
  onOpenProposals,
  onOpenOverlaps,
  onOpenReview,
}: {
  sourceKnowledge?: SourceGraphPage;
  decisions?: {
    items: {
      id: string;
      title: string;
      reason: string;
      members: string[];
      kind: string;
      impact: string;
    }[];
    total: number;
    budget_exceeded: boolean;
  };
  onOpenDecision?: (kind: string, id: string) => void;
  /** The decisions are on their way: neither the list nor the fallback beneath is drawn. */
  decisionsLoading?: boolean;
  loading?: boolean;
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
  /** Opens the change sets waiting, to review them. */
  onOpenPending: () => void;
  /** Opens what the analysis proposes, to review it. */
  onOpenProposals: () => void;
  /** Opens the waiting sets that speak of the same thing, side by side. */
  onOpenOverlaps: () => void;
  /** Opens the knowledge review inbox, where the project has review enabled. */
  onOpenReview?: () => void;
}) {
  const { t } = useTranslation('project');
  const { t: reviewText } = useTranslation('review');
  const [unfolded, setUnfolded] = useState(false);
  const bodyId = useId();
  const specular = useSpecular<HTMLButtonElement>();
  const graph = useMemo(
    () => (snapshot ? conceptGraph(snapshot, snapshot.tables) : undefined),
    [snapshot],
  );
  const hasSnapshotGraph = Boolean(
    snapshot &&
    ((graph?.concepts.length ?? 0) > 0 ||
      snapshot.tables.length > 0 ||
      (snapshot.terms?.length ?? 0) > 0),
  );
  const hasSourceGraph = Boolean(
    sourceKnowledge?.has_usable_knowledge && sourceKnowledge.indexed.nodes > 0,
  );
  // A recheck can remove the data temporarily. Keep only the last settled layout,
  // never its contents; a project with no knowledge starts and stays compact.
  const readyLayout = hasSnapshotGraph
    ? 'preview'
    : hasSourceGraph
      ? 'sources'
      : loading
        ? null
        : 'empty';
  const [settledLayout, setSettledLayout] = useState(readyLayout ?? 'empty');
  if (readyLayout !== null && readyLayout !== settledLayout) setSettledLayout(readyLayout);
  const layout = readyLayout ?? settledLayout;
  const showPreview = layout === 'preview';
  const pending = changes.filter((c) => c.status === 'pending').length;
  // Counted as the knowledge graph counts them, so the numbers agree where both show.
  const proposals = snapshot
    ? proposalsOf(snapshot.tables, snapshot.metrics, snapshot.definition_pairs).length
    : 0;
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
  // Kept while what is new is: a new map every render would draw the graph afresh.
  const lit = useMemo(
    () => (snapshot ? reachedNodes(recent, snapshot) : undefined),
    [recent, snapshot],
  );
  const gained = (['concept', 'relation_type', 'metric', 'term'] as const)
    .map((kind) => ({
      kind,
      count: recent.filter((r) => r.kind === kind && r.how === 'added').length,
    }))
    .filter((g) => g.count > 0);
  const recentSummary = gained.length
    ? `${t('panel.recent')} ${gained
        .map((g) => t(`panel.recentKind.${g.kind}`, { count: g.count }))
        .join(' · ')}`
    : '';
  const repeatedRow = { label: t('panel.repeated'), count: repeated, open: onOpenOverlaps };
  const passedOnRow = onOpenPassedOn
    ? [{ label: t('panel.passedOn'), count: passedOn, open: onOpenPassedOn }]
    : [];
  const doubtedRow = {
    label: t('panel.doubtedConcepts'),
    count: doubted,
    open: () => onOpenKnowledge({ focus: { kind: 'list', list: 'reviews' }, drill: null }),
  };
  // Worth a look, and not a decision (docs/automatic-knowledge-and-review-strategy.md §5–6):
  // waiting proposals that say the same thing, questions the QuerySpec passed on, concepts
  // in doubt. Each says its own count; none adds to the decisions'.
  const others = [repeatedRow, ...passedOnRow, doubtedRow].filter((c) => c.count > 0);
  // What waits, said by kind, as before the decisions: drawn only when their read failed.
  const byKind = [
    repeatedRow,
    ...passedOnRow,
    // Each reviewed where it can be reviewed best: its own window, not a list in the graph.
    { label: t('panel.pendingChanges'), count: pending, open: onOpenPending },
    { label: t('panel.changedMetrics'), count: proposals, open: onOpenProposals },
    doubtedRow,
  ].filter((c) => c.count > 0);
  const decisionsFailed = !decisions && !decisionsLoading;
  const checks = decisionsFailed ? byKind : [];
  // While the decisions come, their place is held where a change waits that may ask one
  // (a set waiting, a proposal); a project with none is not given a card to take away.
  const holdDecisions = decisionsLoading && !decisions && pending + proposals > 0;
  const metrics = snapshot?.metrics.filter((m) => m.status === 'valid') ?? [];
  const latest = [...versions].sort((x, y) => y.version - x.version);
  // These counts have different units (questions, change sets, columns, concepts).
  // Show categories rather than presenting their sum as independent problems.
  const toCheck = decisions?.total ?? checks.length;

  return (
    <aside
      className="knowledge-deck knowledge-deck-ready"
      aria-label={t('panel.knowledge')}
      data-folded={!unfolded || undefined}
    >
      {/* A phone: the deck is one line, what it holds in brief, opened on asking, so the
          conversation is on the first screen. Wider, it is always open and this is not shown. */}
      <button
        type="button"
        className="deck-fold"
        aria-expanded={unfolded}
        aria-controls={bodyId}
        onClick={() => setUnfolded((u) => !u)}
      >
        <GitBranch size={16} aria-hidden="true" />
        <strong>{t('panel.knowledge')}</strong>
        <span>
          {sourceKnowledge?.indexed?.nodes
            ? t('panel.sourceCounts', {
                nodes: sourceKnowledge.indexed.nodes,
                edges: sourceKnowledge.indexed.edges,
              })
            : t('panel.counts', {
                concepts: graph?.concepts.length ?? 0,
                metrics: metrics.length,
                terms: snapshot?.terms?.length ?? 0,
              })}
        </span>
        {toCheck > 0 && (
          <span className="deck-count" data-tone="warning">
            {t('panel.foldCheck', { count: toCheck })}
          </span>
        )}
        <ChevronDown size={15} aria-hidden="true" />
      </button>
      <div id={bodyId} className="deck-body">
        {onOpenReview && (
          <button
            type="button"
            className="deck-review"
            title={reviewText('registry.title')}
            onClick={onOpenReview}
          >
            <ClipboardCheck size={16} aria-hidden="true" />
            <span>{reviewText('registry.title')}</span>
            <ChevronRight size={15} aria-hidden="true" />
          </button>
        )}
        {/* The knowledge opens as the graph itself: nothing to choose on the way there. */}
        <button
          type="button"
          className="glass glass-card drill-card"
          data-refract=""
          aria-label={t('panel.openGraph')}
          disabled={loading && !sourceKnowledge?.has_usable_knowledge}
          aria-busy={loading && !sourceKnowledge?.has_usable_knowledge}
          aria-describedby="deck-knowledge-gist"
          onPointerMove={specular}
          onClick={() => onOpenKnowledge()}
        >
          <span
            id="deck-knowledge-gist"
            className="drill-card-gist deck-knowledge-gist"
            data-layout={layout}
          >
            <span className="deck-card-head">
              <DeckSymbol icon={GitBranch} />
              <span>
                <strong>{t('panel.knowledge')}</strong>
                <small>{t('panel.knowledgeCaption')}</small>
              </span>
              <ArrowUpRight size={16} aria-hidden="true" />
            </span>
            {showPreview ? (
              <>
                <span className="deck-graph-slot">
                  {snapshot && hasSnapshotGraph ? (
                    <TracedGraphGlance snapshot={snapshot} recent={lit} />
                  ) : (
                    <span aria-hidden="true" />
                  )}
                </span>
                <span className="deck-figures">
                  <Figure
                    value={hasSnapshotGraph ? graph?.concepts.length : undefined}
                    label={t('panel.deck.concepts')}
                  />
                  <Figure
                    value={
                      hasSnapshotGraph
                        ? snapshot?.tables.length
                          ? metrics.length
                          : (graph?.links.length ?? 0)
                        : undefined
                    }
                    label={t(
                      !snapshot || snapshot.tables.length
                        ? 'panel.deck.metrics'
                        : 'panel.deck.relations',
                    )}
                  />
                  <Figure
                    value={hasSnapshotGraph ? (snapshot?.terms?.length ?? 0) : undefined}
                    label={t('panel.deck.terms')}
                  />
                </span>
              </>
            ) : layout === 'sources' ? (
              <span className="deck-figures deck-source-figures">
                <Figure
                  value={hasSourceGraph ? sourceKnowledge?.indexed.nodes : undefined}
                  label={t('panel.sourceNodes')}
                />
                <Figure
                  value={hasSourceGraph ? sourceKnowledge?.indexed.edges : undefined}
                  label={t('panel.deck.relations')}
                />
                <Figure
                  value={hasSourceGraph ? sourceKnowledge?.indexed.documents : undefined}
                  label={t('panel.sourceUnits')}
                />
              </span>
            ) : loading ? (
              <span aria-hidden="true" />
            ) : (
              <span className="deck-later">{t('panel.graphLater')}</span>
            )}
            {(showPreview || gained.length > 0) && (
              <span className="deck-recent" aria-hidden={gained.length === 0 || undefined}>
                {gained.length > 0 && (
                  <>
                    <span className="knowledge-recent-dot" aria-hidden="true" />
                    <span title={recentSummary}>{recentSummary}</span>
                  </>
                )}
              </span>
            )}
          </span>
        </button>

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
          className="glass glass-card drill-card"
          data-refract=""
          aria-label={t('panel.openSources')}
          aria-describedby="deck-sources-gist"
          onPointerMove={specular}
          onClick={(event) => onOpenSources(undefined, event.currentTarget.getBoundingClientRect())}
        >
          <span className="deck-card-head">
            <DeckSymbol icon={Database} />
            <span>
              <strong>{t('panel.sources')}</strong>
            </span>
            <ArrowRight size={15} aria-hidden="true" />
          </span>
          <span id="deck-sources-gist" className="deck-sources">
            {sources.map((s) => (
              <span key={s.kind} data-none={s.value === null || s.value === 0 || undefined}>
                <s.icon size={14} aria-hidden="true" />
                <span>{s.title}</span>
                <strong>{displayValue(s.value)}</strong>
              </span>
            ))}
          </span>
        </button>

        {(Boolean(decisions?.total) ||
          holdDecisions ||
          (decisionsFailed ? checks : others).length > 0) && (
          <section
            className="glass deck-check"
            aria-label={t('panel.toCheck')}
            aria-busy={holdDecisions || undefined}
          >
            <h2 className="deck-card-head">
              <DeckSymbol icon={ClipboardCheck} />
              <span>
                <strong>{t('panel.toCheck')}</strong>
              </span>
              {decisionsFailed && (
                <strong className="deck-count" data-tone="warning">
                  {t('panel.checkCategories', { count: checks.length })}
                </strong>
              )}
            </h2>
            {holdDecisions && (
              <span className="deck-loading deck-check-loading" role="status">
                <span>{t('panel.priorityDecisions')}</span>
                <span className="deck-check-pending" aria-hidden="true" />
                <span className="visually-hidden">{t('panel.decisionsLoading')}</span>
              </span>
            )}
            <ul className="deck-check-list">
              {decisions && decisions.total > 0 && (
                <li>
                  <button type="button" onClick={() => onOpenDecision?.('all', '')}>
                    <span>{t('panel.priorityDecisions')}</span>
                    <strong>{decisions.total.toLocaleString(locale())}</strong>
                    <ChevronRight size={14} aria-hidden="true" />
                  </button>
                </li>
              )}
              {(decisionsFailed ? checks : others).map((check) => (
                <li
                  key={check.label}
                  className={decisionsFailed ? undefined : 'deck-check-information'}
                >
                  <button type="button" onClick={check.open}>
                    <span title={check.label}>{check.label}</span>
                    <strong>{check.count.toLocaleString(locale())}</strong>
                    <ChevronRight size={14} aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
            {decisions?.budget_exceeded && (
              <p className="field-hint">{t('panel.decisionBudget')}</p>
            )}
          </section>
        )}

        {latest.length > 1 && (
          // How it grew opens the graph on its newest version, where each version says what
          // it changed.
          <button
            type="button"
            className="glass glass-card drill-card"
            data-refract=""
            aria-label={t('panel.growth')}
            aria-describedby="deck-growth-gist"
            onPointerMove={specular}
            onClick={() => onOpenKnowledge(undefined, latest[0].version)}
          >
            <span id="deck-growth-gist" className="drill-card-gist">
              <span className="deck-card-head">
                <DeckSymbol icon={TrendingUp} />
                <span>
                  <strong>{t('panel.growth')}</strong>
                  <small>
                    {t('panel.growthLast', {
                      version: latest[0].version,
                      count: latest[0].valid_metrics,
                    })}
                  </small>
                </span>
              </span>
              <GrowthStrands versions={versions} />
            </span>
          </button>
        )}
      </div>
    </aside>
  );
}
