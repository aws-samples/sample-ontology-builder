import {
  ArrowRight,
  ArrowUpRight,
  Braces,
  ChevronRight,
  Database,
  FileText,
  GitBranch,
} from 'lucide-react';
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
  tableTitle,
  type Reached,
} from '../../lib/knowledge';
import type { View } from '../source/knowledge-focus';
import { conceptsToReview } from '../source/KnowledgeLists';
import { Drill, DrillProvider } from '../../components/Drill';
import { useSpecular } from '../../components/Glass';
import { laneOf } from '../../lib/knowledge-map';
import { Constellation } from './Constellation';
import { GrowthStrands } from './GrowthStrands';
import { LinkWeb } from './LinkWeb';
import './deck.css';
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

// The hues of the table kinds, as the knowledge graph draws them.
const LANE_RGB = { event: '200 154 110', reference: '125 151 201', snapshot: '83 156 158' };

/** A count said large, with what it counts beneath. */
function Figure({ value, label }: { value: number; label: string }) {
  return (
    <span className="deck-figure">
      <strong>{value.toLocaleString(locale())}</strong>
      <small>{label}</small>
    </span>
  );
}

const when = (at: string) =>
  new Intl.DateTimeFormat(locale(), { month: 'short', day: 'numeric' }).format(new Date(at));

export function displayValue(value: SourceSummary['value']) {
  return value === undefined ? '···' : value === null ? '—' : value.toLocaleString(locale());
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
  const specular = useSpecular<HTMLButtonElement>();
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

  const concepts = [...(snapshot?.concepts ?? [])].sort(
    (x, y) => y.bindings.length - x.bindings.length,
  );
  const metrics = snapshot?.metrics.filter((m) => m.status === 'valid') ?? [];
  const latest = [...versions].sort((x, y) => y.version - x.version);
  const checks = [
    ...(repeated > 0
      ? [
          {
            label: t('panel.repeated'),
            count: repeated,
            open: () => openSteward({ seed: t('panel.repeatedSeed') }),
          },
        ]
      : []),
    ...(passedOn > 0 && onOpenPassedOn
      ? [{ label: t('panel.passedOn'), count: passedOn, open: onOpenPassedOn }]
      : []),
    ...review.map((r) => ({
      label: r.label,
      count: r.count,
      open: () => onOpenKnowledge({ focus: { kind: 'list', list: r.list }, drill: null }),
    })),
  ];
  const toCheck = checks.reduce((sum, c) => sum + c.count, 0);

  return (
    <aside className="knowledge-deck" aria-label={t('panel.knowledge')}>
      <DrillProvider>
        <Drill
          id="knowledge"
          title={t('panel.knowledge')}
          card={
            <>
              <span className="deck-card-head">
                <span className="deck-symbol" aria-hidden="true">
                  <GitBranch size={18} />
                </span>
                <span>
                  <strong>{t('panel.knowledge')}</strong>
                  <small>{t('panel.knowledgeCaption')}</small>
                </span>
                <ArrowUpRight size={16} aria-hidden="true" />
              </span>
              {snapshot?.tables.length ? (
                <>
                  <Constellation snapshot={snapshot} recent={lit} />
                  <span className="deck-figures">
                    <Figure value={graph?.concepts.length ?? 0} label={t('panel.deck.concepts')} />
                    <Figure value={metrics.length} label={t('panel.deck.metrics')} />
                    <Figure value={snapshot.terms?.length ?? 0} label={t('panel.deck.terms')} />
                  </span>
                </>
              ) : (
                <span className="deck-later">{t('panel.graphLater')}</span>
              )}
              {gained.length > 0 && (
                <span className="deck-recent">
                  <span className="knowledge-recent-dot" aria-hidden="true" />
                  {t('panel.recent')}{' '}
                  {gained
                    .map((g) => t(`panel.recentKind.${g.kind}`, { count: g.count }))
                    .join(' · ')}
                </span>
              )}
            </>
          }
          popover={({ drill }) => (
            <div className="deck-popover">
              <section>
                <h3>{t('panel.deck.concepts')}</h3>
                {concepts.length === 0 && <p className="deck-empty">{t('panel.deck.empty')}</p>}
                {concepts.slice(0, 8).map((c) => (
                  <button
                    key={c.name}
                    type="button"
                    className="drill-row"
                    onClick={() => drill(`concept:${c.name}`)}
                  >
                    <span className="deck-dot" data-kind="concept" aria-hidden="true" />
                    <span className="deck-row-text">
                      <strong>{c.label || c.name}</strong>
                      <small>{t('panel.deck.conceptTables', { count: c.bindings.length })}</small>
                    </span>
                    <ChevronRight size={15} aria-hidden="true" />
                  </button>
                ))}
                {concepts.length > 8 && (
                  <p className="deck-more">
                    {t('panel.deck.moreInGraph', { count: concepts.length - 8 })}
                  </p>
                )}
              </section>
              <section>
                <h3>{t('panel.deck.metrics')}</h3>
                <ul className="deck-chips">
                  {metrics.slice(0, 12).map((m) => (
                    <li key={m.id}>{m.label}</li>
                  ))}
                  {metrics.length === 0 && <li className="deck-empty">{t('panel.deck.empty')}</li>}
                </ul>
              </section>
              <button type="button" className="deck-action" onClick={() => onOpenKnowledge()}>
                <GitBranch size={14} aria-hidden="true" />
                {t('panel.deck.openGraph')}
              </button>
            </div>
          )}
          panelTitle={(detail) =>
            concepts.find((c) => `concept:${c.name}` === detail)?.label ?? t('panel.knowledge')
          }
          panel={({ detail }) => {
            const concept = concepts.find((c) => `concept:${c.name}` === detail);
            if (!concept || !snapshot) return null;
            const bound = new Set(concept.bindings.map((b) => b.table));
            const counted = metrics.filter((m) => bound.has(m.table));
            return (
              <div className="deck-detail">
                {concept.synonyms.length > 0 && (
                  <p className="deck-synonyms">
                    <span>{t('panel.deck.synonyms')}</span> {concept.synonyms.join(' · ')}
                  </p>
                )}
                <h3>{t('panel.deck.lives')}</h3>
                <LinkWeb
                  hub={concept.label || concept.name}
                  label={t('panel.deck.lives')}
                  items={concept.bindings.map((b) => {
                    const table = snapshot.tables.find((x) => x.id === b.table);
                    const lane = table ? laneOf(table) : 'snapshot';
                    return {
                      key: `${b.table}:${b.columns.join(',')}`.replace(/[^\w-]/g, '_'),
                      rgb: LANE_RGB[lane],
                      content: (
                        <>
                          <span className="deck-dot" data-lane={lane} aria-hidden="true" />
                          <span className="deck-row-text">
                            <strong>{table ? tableTitle(table) : b.table}</strong>
                            <small>
                              <code>{b.columns.join(', ')}</code>
                              {b.identity && <em> · {t('panel.deck.identity')}</em>}
                            </small>
                          </span>
                        </>
                      ),
                    };
                  })}
                />
                <h3>{t('panel.deck.measured')}</h3>
                {counted.length ? (
                  <ul className="deck-chips">
                    {counted.map((m) => (
                      <li key={m.id}>{m.label}</li>
                    ))}
                  </ul>
                ) : (
                  <p className="deck-empty">{t('panel.deck.noMetrics')}</p>
                )}
                <button
                  type="button"
                  className="deck-action"
                  onClick={() =>
                    onOpenKnowledge({ focus: { kind: 'concept', id: concept.name }, drill: null })
                  }
                >
                  <GitBranch size={14} aria-hidden="true" />
                  {t('panel.deck.inGraph')}
                </button>
              </div>
            );
          }}
        />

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

        {checks.length > 0 && (
          <Drill
            id="check"
            title={t('panel.toCheck')}
            className="deck-check"
            card={
              <span className="deck-card-head">
                <span className="deck-pulse" aria-hidden="true" />
                <span>
                  <strong>{t('panel.toCheck')}</strong>
                  <small>{checks.map((c) => c.label).join(' · ')}</small>
                </span>
                <strong className="deck-count" data-tone="warning">
                  {toCheck.toLocaleString(locale())}
                </strong>
              </span>
            }
            popover={() => (
              <div className="deck-popover">
                {checks.map((c) => (
                  <button key={c.label} type="button" className="drill-row" onClick={c.open}>
                    <span className="deck-row-text">
                      <strong>{c.label}</strong>
                    </span>
                    <strong className="deck-count" data-tone="warning">
                      {c.count.toLocaleString(locale())}
                    </strong>
                    <ChevronRight size={15} aria-hidden="true" />
                  </button>
                ))}
              </div>
            )}
          />
        )}

        {latest.length > 1 && (
          <Drill
            id="growth"
            title={t('panel.growth')}
            card={
              <>
                <span className="deck-card-head">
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
              </>
            }
            popover={() => (
              <ol className="deck-popover deck-versions">
                {latest.slice(0, 10).map((v, i) => (
                  <li key={v.version}>
                    <button
                      type="button"
                      className="drill-row"
                      aria-label={t('panel.growthPoint', {
                        version: v.version,
                        count: v.valid_metrics,
                      })}
                      onClick={() => onOpenKnowledge(undefined, v.version)}
                    >
                      <span className="deck-version">v{v.version}</span>
                      <span className="deck-row-text">
                        <strong>
                          {t('panel.deck.versionMetrics', { count: v.valid_metrics })}
                        </strong>
                        <small>
                          {t(`panel.deck.applied.${v.applied}`)} · {when(v.created_at)}
                          {i === 0 && ` · ${t('panel.deck.latest')}`}
                        </small>
                      </span>
                      <ChevronRight size={15} aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ol>
            )}
          />
        )}
      </DrillProvider>
    </aside>
  );
}
