import {
  ArrowRight,
  ArrowUpRight,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Database,
  FileText,
  GitBranch,
  Sparkles,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { TFunction } from 'i18next';
import { useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { locale } from '../../i18n';
import { runProgress, type AnalysisRun } from '../../lib/analyses';
import { conceptGraph } from '../../lib/concept-graph';
import { reachedNodes, type KnowledgeSnapshot, type Reached } from '../../lib/knowledge';
import type { View } from '../source/knowledge-focus';
import { useSpecular } from '../../components/Glass';
import { TracedGraphGlance } from './GraphGlance';
import { SourceGraphGlance } from './CosmicGraphGlance';
import './deck.css';
import type { SourceGraphPage } from '../../lib/source-knowledge';

/** The kinds of source: where the knowledge comes from. */
export type SourceKind = 'databases' | 'documents' | 'definitions' | 'apis';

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
  definitions?: number,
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
    {
      kind: 'definitions',
      icon: Sparkles,
      title: t('sources.definitions'),
      caption: t('sources.definitionsCaption'),
      value: definitions,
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
  return value === undefined ? '···' : value === null ? '-' : value.toLocaleString(locale());
}

/**
 * What the project knows, at a glance: the knowledge graph in miniature, where it
 * comes from (the sources, opened as their own list), and the way to its review inbox.
 */
export function KnowledgePanel({
  sourceKnowledge,
  loading = false,
  snapshot,
  sources,
  running = [],
  recent = NO_REACHED,
  onOpenKnowledge,
  onOpenSources,
  onOpenReview,
  projectName,
}: {
  /** The project's name, heading its knowledge card (the shell's back link no longer
   * names it); the card says "knowledge" until the name is known. */
  projectName?: string;
  sourceKnowledge?: SourceGraphPage;
  loading?: boolean;
  snapshot: KnowledgeSnapshot | undefined;
  sources: SourceSummary[];
  /** Analyses in progress. */
  running?: AnalysisRun[];
  /** What the knowledge gained lately. */
  recent?: Reached[];
  /** Opens the knowledge graph, on a concept or a list, or on a version, when given. */
  onOpenKnowledge: (initial?: View, version?: number) => void;
  /** Opens the sources, on one kind when given. */
  onOpenSources: (kind: SourceKind | undefined, origin: DOMRect) => void;
  /** Opens the knowledge review inbox, including decisions and follow-up work. */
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
  // Reserve the graph and figures on the first read so the history below cannot
  // stretch into their space. Rechecks retain the last settled layout, not its data.
  const readyLayout = hasSnapshotGraph
    ? 'preview'
    : hasSourceGraph
      ? 'sources'
      : loading
        ? null
        : 'empty';
  const [settledLayout, setSettledLayout] = useState(readyLayout ?? 'preview');
  if (readyLayout !== null && readyLayout !== settledLayout) setSettledLayout(readyLayout);
  const layout = readyLayout ?? settledLayout;
  const showPreview = layout === 'preview';
  // Kept while what is new is: a new map every render would draw the graph afresh.
  const lit = useMemo(
    () => (snapshot ? reachedNodes(recent, snapshot) : undefined),
    [recent, snapshot],
  );
  const added = (...kinds: Reached['kind'][]) =>
    recent.filter((r) => kinds.includes(r.kind) && r.how === 'added').length;
  const gained = (
    [
      { kind: 'concept', count: added('concept', 'term') },
      { kind: 'relation_type', count: added('relation_type') },
      { kind: 'metric', count: added('metric') },
    ] as const
  ).filter((g) => g.count > 0);
  const recentSummary = t('panel.recent', {
    items: gained
      .map((g) => t(`panel.recentKind.${g.kind}`, { count: g.count }))
      .join(t('panel.recentAnd')),
  });
  const metrics = snapshot?.metrics.filter((m) => m.status === 'valid') ?? [];
  // Counted as the knowledge screen counts them (KnowledgeLists.tsx listCount): a concept
  // a person defined is one of the project's concepts too.
  const defined = snapshot?.terms?.length ?? 0;
  const concepts = (graph?.concepts.length ?? 0) + defined;

  return (
    <aside
      className="knowledge-deck knowledge-deck-ready"
      aria-label={t('panel.knowledge')}
      aria-busy={loading || undefined}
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
        {!loading && (
          <span>
            {sourceKnowledge?.indexed?.nodes
              ? t('panel.sourceCounts', {
                  nodes: sourceKnowledge.indexed.nodes,
                  edges: sourceKnowledge.indexed.edges,
                })
              : t('panel.counts', {
                  concepts,
                  metrics: metrics.length,
                  terms: defined,
                })}
          </span>
        )}
        <ChevronDown size={15} aria-hidden="true" />
      </button>
      <div id={bodyId} className="deck-body">
        <section className="glass deck-knowledge-card">
          {/* The knowledge opens as the graph itself: nothing to choose on the way there. */}
          <button
            type="button"
            className="glass-card drill-card deck-knowledge-open"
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
                <span className="deck-card-title">
                  <strong title={projectName}>{projectName ?? t('panel.knowledge')}</strong>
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
                      value={hasSnapshotGraph ? concepts : undefined}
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
                      value={hasSnapshotGraph ? defined : undefined}
                      label={t('panel.deck.terms')}
                    />
                  </span>
                </>
              ) : layout === 'sources' ? (
                <>
                  {/* No database knowledge yet: the documents' own knowledge is the graph. */}
                  <span className="deck-graph-slot">
                    {hasSourceGraph && sourceKnowledge?.nodes?.length ? (
                      <SourceGraphGlance page={sourceKnowledge} />
                    ) : (
                      <span aria-hidden="true" />
                    )}
                  </span>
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
                </>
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
        </section>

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
          className="glass glass-card drill-card deck-source-card"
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
              <span
                key={s.kind}
                data-source-kind={s.kind}
                data-none={s.value === null || s.value === 0 || undefined}
              >
                <s.icon size={14} aria-hidden="true" />
                <span>{s.title}</span>
                <strong>{displayValue(s.value)}</strong>
              </span>
            ))}
          </span>
        </button>
      </div>
    </aside>
  );
}
