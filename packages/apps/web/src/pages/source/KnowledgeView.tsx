import { useInfiniteQuery, useMutation, useQuery } from '@tanstack/react-query';
import {
  Box,
  FlaskConical,
  History,
  List,
  Map as MapIcon,
  RefreshCw,
  Search,
  X,
} from 'lucide-react';
import { lazy, Suspense, useDeferredValue, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isAbsent, LoadError } from '../../components/LoadError';
import { Button } from '../../components/Button';
import { Select } from '../../components/Select';
import { Dialog } from '../../components/Dialog';
import { KnowledgeReviewInbox } from '../project/KnowledgeReviewInbox';
import { PendingReview } from '../project/PendingReview';
import i18n, { locale } from '../../i18n';
import { conceptGraph } from '../../lib/concept-graph';
import {
  knowledgeApi,
  reachedNodes,
  tableTitle,
  type ConceptKnowledge,
  shownLabel,
  initialKnowledge,
} from '../../lib/knowledge';
import { projectGraphApi, type ProjectGraphRead } from '../../lib/project-graph';
import { unifiedConceptGraph } from '../../lib/unified-concept-graph';
import { ConceptFocusMap } from './ConceptFocusMap';
import { ConceptMap } from './ConceptMap';
import { FocusMap } from './FocusMap';
import {
  LIST_TITLE,
  type Drill,
  type Focus,
  type KnowledgeScope,
  type ListKind,
  type View,
} from './knowledge-focus';
import { DraftBar } from './DraftBar';
import { DraftProvider } from './DraftContext';
import { usePendingChanges } from './usePendingReview';
import { KnowledgeInspector } from './KnowledgeInspector';
import { listCount } from './KnowledgeLists';
import { KnowledgeMap } from './KnowledgeMap';
import { VersionChanges } from './VersionChanges';
import { useDocumentSources } from '../documents/useDocumentSources';
import {
  foundCount,
  foundNodes,
  foundTables,
  listNodes,
  searchKnowledge,
  traceNodes,
  type AnswerTrace,
} from './knowledge-search';
import { keys } from '../../lib/query-keys';
import { EvaluationDialog } from '../evaluation/EvaluationDialog';
import { KnowledgeVersionPicker } from './KnowledgeVersionPicker';
import { TranslationStatus } from './LanguageForms';
import { KnowledgeLoading, KnowledgeWaiting } from './KnowledgeLoading';
import { EvidenceReview } from './EvidenceReview';
import { RejectionMemory } from './RejectionMemory';
import type { AnalysisRun } from '../../lib/analyses';
import { useRealtimeQuery } from '../../lib/useRealtime';
import './knowledge-toolbar.css';

// three.js comes only with the model, when it is asked for.
const KnowledgeDiorama = lazy(() => import('./KnowledgeDiorama'));
// One empty list, so a snapshot of no concepts does not rebuild the model each render.
const NO_CONCEPTS: ConceptKnowledge[] = [];

export function useKnowledge(projectId: string) {
  return useKnowledgeRead(projectId).query;
}

/** The initial realtime authority can reset reads made before its acknowledgement. */
export function useKnowledgeRead(projectId: string) {
  // Translation and graph completion can update knowledge after analysis has finished.
  const realtime = useRealtimeQuery(
    projectId,
    'knowledge',
    keys.knowledge.all(projectId),
    '',
    true,
    false,
  );
  const query = useQuery({
    queryKey: keys.knowledge.active(projectId),
    queryFn: async () => {
      try {
        return await knowledgeApi.active(projectId);
      } catch (error) {
        // No publication yet is a loaded empty state, not a failed request that
        // switches back to first-load placeholders whenever it is invalidated.
        if (isAbsent(error)) return null;
        throw error;
      }
    },
    retry: false,
    // The whole snapshot, and what is drawn from it (the concept graph, its layout): read
    // again when a change or a finished run invalidates it, not each time the tab is
    // looked at again after a short while.
    staleTime: (query) => (query.state.data === null ? 15_000 : 5 * 60_000),
  });
  return { query, realtime };
}

export type KnowledgeMode = 'graph' | 'tables';

/** The concept graph counts concepts first; a database's map counts its tables and joins. */
const CHIPS: Record<KnowledgeMode, ListKind[]> = {
  graph: ['concepts', 'tables', 'metrics', 'terms', 'reviews', 'proposals'],
  tables: ['tables', 'joins', 'metrics', 'codes', 'terms', 'proposals'],
};

const sameDrill = (a: Drill | null, b: Drill | null) => a?.kind === b?.kind && a?.id === b?.id;

/** What going back from `now` to `view` returns to, in words. */
function describe(view: View, now: View, scope: KnowledgeScope, mode: KnowledgeMode): string {
  const title = (id: string) => {
    const table = scope.snapshot.tables.find((t) => t.id === id);
    return table ? tableTitle(table) : id;
  };
  const concept = (name: string) =>
    shownLabel(scope.concepts.concepts.find((c) => c.concept.name === name)?.concept ?? {}, name);
  const { focus, drill } = view;
  const key = (f: Focus | null) => (!f ? '' : f.kind === 'list' ? f.list : `${f.kind}:${f.id}`);
  // Going back only folds the map up again: say so, not the table that stays open.
  if (key(focus) === key(now.focus) && !sameDrill(drill, now.drill)) {
    if (!drill) return i18n.t(mode === 'graph' ? 'concepts:view.graph' : 'concepts:view.map');
    return drill.kind === 'table'
      ? i18n.t('concepts:view.columns', { table: title(drill.id) })
      : i18n.t('concepts:view.conceptTables', { concept: concept(drill.id) });
  }
  if (!focus) return i18n.t('concepts:view.summary');
  if (focus.kind === 'list') return LIST_TITLE[focus.list];
  if (focus.kind === 'table') return title(focus.id);
  if (focus.kind === 'concept') return concept(focus.id);
  if (focus.kind === 'document') {
    return scope.documents.find((d) => d.id === focus.id)?.name ?? i18n.t('concepts:view.document');
  }
  const join = scope.snapshot.joins.find((j) => j.id === focus.id);
  return join
    ? `${title(join.child_table)} → ${title(join.parent_table)}`
    : i18n.t('concepts:view.join');
}

/**
 * What the analysis learned, as a picture and in words. `graph` is the project's
 * knowledge as concepts; `tables` is one database's tables and joins.
 * A click opens something on the right; a second click drills the picture into it.
 * Each step is kept, so going back retraces them.
 */
export function KnowledgeView(props: Parameters<typeof CanonicalKnowledgeView>[0]) {
  return <CanonicalKnowledgeView {...props} />;
}

export function CanonicalKnowledgeView({
  projectId,
  sourceId,
  mode = 'tables',
  canEdit = false,
  onOpenDocument,
  initial,
  initialVersion,
  trace,
  running,
}: {
  projectId: string;
  sourceId?: string;
  mode?: KnowledgeMode;
  /** Edits apply at once; without it they are sent as proposals. */
  canEdit?: boolean;
  /** Opens a document with its analysis, from the knowledge graph. */
  onOpenDocument?: (id: string) => void;
  /** Opened on this (a concept or a list picked in the knowledge panel). */
  initial?: View;
  /** Opened on this version, with what it changed (a point on the growth line). */
  initialVersion?: number;
  /** Opened on what an answer was counted from, lit on the map. */
  trace?: AnswerTrace;
  running?: AnalysisRun;
}) {
  const { t } = useTranslation('concepts');
  const active = useKnowledge(projectId);
  // An earlier version, looked back at: read only, without what waits for the active one.
  const [at, setAt] = useState<number | null>(initialVersion ?? null);
  const [told, setTold] = useState(initialVersion !== undefined);
  // Open a requested version dialog after the containing knowledge dialog has mounted.
  const [dialogsReady, setDialogsReady] = useState(false);
  useEffect(() => {
    const frame = requestAnimationFrame(() => setDialogsReady(true));
    return () => cancelAnimationFrame(frame);
  }, []);
  const [shownTrace, setShownTrace] = useState<AnswerTrace | null>(trace ?? null);
  // The overview as a model to turn over, beside the map (knowledge-diorama.ts).
  const [model, setModel] = useState(false);
  const [evaluating, setEvaluating] = useState(false);
  const versions = useQuery({
    queryKey: keys.knowledge.versions(projectId),
    queryFn: () => knowledgeApi.versions(projectId),
    select: (data) => data.versions,
  });
  const earlier = useQuery({
    queryKey: keys.knowledge.at(projectId, at),
    queryFn: () => knowledgeApi.version(projectId, at!),
    enabled: at !== null,
    staleTime: Infinity,
    // An earlier version looked at is let go soon after: each is a whole snapshot.
    gcTime: 60_000,
  });
  const past = at !== null && at !== active.data?.version.version;
  const knowledge = past ? earlier : active;
  const documents = useDocumentSources(projectId, mode === 'graph');
  const pending = usePendingChanges(projectId);
  const recent = useQuery({
    queryKey: keys.knowledge.recent(projectId),
    queryFn: () => knowledgeApi.recent(projectId),
    enabled: mode === 'graph' && !past,
  });
  const recentNodes = useMemo(
    () =>
      recent.data && knowledge.data
        ? reachedNodes(recent.data.reached, knowledge.data.snapshot)
        : undefined,
    [recent.data, knowledge.data],
  );
  const [history, setHistory] = useState<View[]>([initial ?? { focus: null, drill: null }]);
  const current = history[history.length - 1].focus;
  const [search, setSearch] = useState('');
  const [origin, setOrigin] = useState('');
  const [perspective, setPerspective] = useState('business');
  const graphLive = useRealtimeQuery(
    projectId,
    'document',
    keys.projectGraph(projectId),
    '',
    mode === 'graph' && !past,
    false,
  );
  const projectGraph = useQuery({
    queryKey: [...keys.projectGraph(projectId), 'overview', origin, perspective],
    queryFn: ({ signal }) => projectGraphApi.read(projectId, { origin, perspective }, signal),
    enabled: mode === 'graph' && !past,
    staleTime: 60_000,
    retry: false,
    refetchInterval: graphLive === 'live' ? false : 30_000,
  });
  const rebuild = useMutation({
    mutationFn: async () => {
      let offset = 0,
        batch = '';
      for (;;) {
        const result = await projectGraphApi.refresh(projectId, offset, batch);
        if (result.next === null) break;
        offset = result.next;
        batch = result.batch;
      }
      await projectGraph.refetch();
    },
  });
  const graphVersion = projectGraph.data?.basis.knowledge_version;
  const { refetch: refreshGraph } = projectGraph;
  const readVersion = knowledge.data?.version.version ?? null;
  const refreshedVersion = useRef<number | null | undefined>(undefined);
  useEffect(() => {
    if (
      !past &&
      !knowledge.isPending &&
      projectGraph.data &&
      graphVersion !== readVersion &&
      refreshedVersion.current !== readVersion
    ) {
      refreshedVersion.current = readVersion;
      void refreshGraph();
    }
  }, [past, graphVersion, readVersion, knowledge.isPending, projectGraph.data, refreshGraph]);
  const remoteWords = useDeferredValue(search.trim());
  const projectKind = current?.kind === 'list' && current.list === 'concepts' ? 'concept' : 'all';
  const showAll =
    current?.kind === 'list' && (current.list === 'project' || current.list === 'concepts');
  const remoteSearch = useInfiniteQuery({
    queryKey: [
      ...keys.projectGraph(projectId),
      projectGraph.data?.basis.manifest,
      'search',
      remoteWords,
      showAll,
      projectKind,
      origin,
      perspective,
    ],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) =>
      projectGraphApi.read(
        projectId,
        {
          manifest: projectGraph.data!.basis.manifest,
          query: remoteWords,
          kind: showAll ? projectKind : '',
          origin,
          perspective,
          offset: pageParam,
        },
        signal,
      ),
    getNextPageParam: (last) => last.next ?? undefined,
    enabled: mode === 'graph' && !past && Boolean(projectGraph.data && (remoteWords || showAll)),
    retry: false,
  });
  const selectedSource =
    current?.kind === 'concept' &&
    (current.id.startsWith('source:') || current.id.startsWith('project:'))
      ? current.id
      : '';
  const sourceNeighbors = useQuery({
    queryKey: [
      ...keys.projectGraph(projectId),
      projectGraph.data?.basis.manifest,
      'neighbors',
      selectedSource,
    ],
    queryFn: ({ signal }) =>
      projectGraphApi.read(
        projectId,
        {
          manifest: projectGraph.data!.basis.manifest,
          node: selectedSource,
        },
        signal,
      ),
    enabled: mode === 'graph' && !past && Boolean(projectGraph.data && selectedSource),
    retry: false,
  });
  const unifiedRead = useMemo((): ProjectGraphRead | undefined => {
    if (!projectGraph.data || past || mode !== 'graph' || graphVersion !== readVersion)
      return undefined;
    const extra = [
      ...((remoteWords || showAll) && remoteSearch.data ? remoteSearch.data.pages : []),
      ...(selectedSource && sourceNeighbors.data ? [sourceNeighbors.data] : []),
    ];
    if (!extra.length) return projectGraph.data;
    return {
      ...projectGraph.data,
      nodes: [
        ...new Map(
          [
            ...projectGraph.data.nodes,
            ...extra.flatMap((r) => [
              ...r.nodes,
              ...(r.context ?? []).filter((n) => n.id === selectedSource),
              ...(r.focus ? [r.focus] : []),
            ]),
          ].map((n) => [n.id, n]),
        ).values(),
      ],
      context: [
        ...new Map(
          [...(projectGraph.data.context ?? []), ...extra.flatMap((r) => r.context ?? [])].map(
            (n) => [n.id, n],
          ),
        ).values(),
      ],
      links: [
        ...new Map(
          [...projectGraph.data.links, ...extra.flatMap((r) => r.links)].map((e) => [e.id, e]),
        ).values(),
      ],
    };
  }, [
    projectGraph.data,
    remoteSearch.data,
    remoteWords,
    sourceNeighbors.data,
    selectedSource,
    past,
    mode,
    showAll,
    graphVersion,
    readVersion,
  ]);
  const inspector = useRef<HTMLElement>(null);
  const { fetchNextPage: nextGraphPage } = remoteSearch;
  // Typing in a list's filter or changing tab keeps the place; opening something else starts at the top.
  const opened = !current
    ? ''
    : current.kind === 'list'
      ? current.list
      : `${current.kind}:${current.id}`;
  const item = current?.kind === 'table' ? current.item : undefined;
  // Something new opens at its top; an opened item scrolls itself into view instead.
  useEffect(() => {
    if (!item && inspector.current) inspector.current.scrollTop = 0;
  }, [opened, item]);
  // With no applied knowledge, the map stands on the project graph alone once it has
  // something, or once a filter is set (an empty filter keeps its controls). A project
  // with nothing at all opens on the start screen and its way into review instead.
  const unfilteredEmpty = !projectGraph.data?.nodes.length && !origin && perspective === 'business';
  const sourceOnly = Boolean(unifiedRead) && !unfilteredEmpty;
  const scope = useMemo((): KnowledgeScope | null => {
    const snapshot = knowledge.data?.snapshot ?? (sourceOnly ? initialKnowledge(projectId) : null);
    if (!snapshot) return null;
    const tables = snapshot.tables.filter((t) => !sourceId || t.source_id === sourceId);
    const ids = new Set(tables.map((t) => t.id));
    const joins = snapshot.joins.filter((j) => ids.has(j.child_table) && ids.has(j.parent_table));
    const metrics = snapshot.metrics.filter((m) => ids.has(m.table));
    const base = conceptGraph(snapshot, tables, documents);
    const unified = unifiedRead ? unifiedConceptGraph(base, unifiedRead) : null;
    return {
      projectId,
      snapshot,
      tables,
      joins,
      metrics,
      concepts: unified?.graph ?? base,
      documents: unified?.documents ?? documents,
      projectGraph: unifiedRead,
      projectList:
        (remoteWords || showAll) && unifiedRead
          ? {
              nodes: remoteSearch.data?.pages.flatMap((page) => page.nodes) ?? [],
              total: remoteSearch.data?.pages[0].total ?? 0,
              loading: remoteSearch.isFetching,
              error: remoteSearch.error,
              more: remoteSearch.hasNextPage,
              loadMore: () => {
                void nextGraphPage();
              },
            }
          : undefined,
      pending: past ? [] : (pending.data ?? []),
    };
  }, [
    knowledge.data,
    sourceOnly,
    sourceId,
    documents,
    past,
    pending.data,
    unifiedRead,
    projectId,
    remoteWords,
    showAll,
    remoteSearch.data,
    remoteSearch.isFetching,
    remoteSearch.error,
    remoteSearch.hasNextPage,
    nextGraphPage,
  ]);

  // The search runs over every concept, table, column and code: once per words, a frame
  // behind the typing, not on each render.
  const searching = useDeferredValue(search);
  const found = useMemo(
    () => (scope ? searchKnowledge(scope, searching) : null),
    [scope, searching],
  );
  const mapGraph = useMemo(() => {
    if (!scope) return null;
    if (!scope.projectGraph) return scope.concepts;
    const represented = new Set(
      scope.projectGraph.nodes.map((node) => (node.applied ? node.origin_id : node.id)),
    );
    return {
      concepts: scope.concepts.concepts.filter((c) => represented.has(c.concept.name)),
      links: scope.concepts.links.filter(
        (link) => represented.has(link.from) && represented.has(link.to),
      ),
      home: new Map([...scope.concepts.home].filter(([, name]) => represented.has(name))),
      standaloneTables: scope.concepts.standaloneTables,
    };
  }, [scope]);

  if (knowledge.isPending) return <KnowledgeLoading running={past ? undefined : running} />;
  // No knowledge applied yet is empty; a read that failed is said as a failure.
  if (knowledge.isError && !isAbsent(knowledge.error)) {
    return <LoadError error={knowledge.error} onRetry={() => void knowledge.refetch()} />;
  }
  if (knowledge.isError || !scope) {
    if (!past && mode === 'graph' && projectGraph.isPending) return <KnowledgeLoading />;
    if (!past && mode === 'graph' && projectGraph.isError)
      return <LoadError error={projectGraph.error} onRetry={() => void projectGraph.refetch()} />;
    if (!past && running) return <KnowledgeLoading running={running} />;
    if (!past && mode === 'graph')
      return (
        <InitialKnowledge
          projectId={projectId}
          canEdit={canEdit}
          hasPending={Boolean(pending.data?.length)}
          loading={pending.isPending}
        />
      );
    return <KnowledgeWaiting note={t('view.empty')} />;
  }
  if (mode === 'tables' && !scope.tables.length) {
    if (!past && running) return <KnowledgeLoading running={running} />;
    return <KnowledgeWaiting note={t('view.noTables')} />;
  }
  const words = search.trim().toLocaleLowerCase(locale());

  // A list opened lights what it lists on the map; a search lights what it found.
  const listed = current?.kind === 'list' ? current.list : null;
  const traced = !listed && shownTrace ? traceNodes(shownTrace, scope) : null;
  const lit = listed ? listNodes(listed, scope) : traced;
  const graphHighlight = found ? foundNodes(found) : (lit?.nodes ?? null);
  const highlight = found ? foundTables(found) : (lit?.tables ?? null);
  const version = knowledge.data?.version;
  const view = history[history.length - 1];
  const drilledTable =
    view.drill?.kind === 'table' ? scope.tables.find((t) => t.id === view.drill!.id) : undefined;
  const drilledConcept =
    view.drill?.kind === 'concept'
      ? scope.concepts.concepts.find((c) => c.concept.name === view.drill!.id)
      : undefined;

  const go = (next: View, replace = false) =>
    setHistory((steps) => [...(replace ? steps.slice(0, -1) : steps), next].slice(-40));
  const focusOn = (focus: Focus, replace = false) => {
    // Drilled in, the picture follows what is opened; a column opened anywhere is shown on
    // its table. A concept drilled into keeps showing while its columns are read.
    let drill = view.drill;
    const inConcept =
      drill?.kind === 'concept' &&
      focus.kind === 'table' &&
      drilledConcept?.tables.includes(focus.id);
    if (
      focus.kind === 'table' &&
      !inConcept &&
      (drill || (focus.tab === 'columns' && focus.item))
    ) {
      drill = { kind: 'table', id: focus.id };
    }
    if (focus.kind === 'concept' && drill) drill = { kind: 'concept', id: focus.id };
    if (focus.kind === 'join' && drill) {
      const join = scope.joins.find((j) => j.id === focus.id);
      if (join && join.child_table !== drill.id && join.parent_table !== drill.id) {
        drill = { kind: 'table', id: join.child_table };
      }
    }
    go({ focus, drill }, replace);
  };
  const drillInto = (drill: Drill, focus?: Focus) => {
    const tab = view.focus?.kind === 'table' ? view.focus.tab : undefined;
    go({
      focus:
        focus ??
        (drill.kind === 'table'
          ? { kind: 'table', id: drill.id, tab }
          : { kind: 'concept', id: drill.id }),
      drill,
    });
  };
  const clear = () => {
    const d = view.drill;
    if (d) {
      const here = view.focus?.kind === d.kind && view.focus.id === d.id;
      if (!here || (view.focus?.kind === 'table' && view.focus.item)) {
        go({ focus: { kind: d.kind, id: d.id } as Focus, drill: d });
      }
    } else if (view.focus) {
      go({ focus: null, drill: null });
    }
  };
  const overview = () => go({ focus: view.focus, drill: null });
  const openList = (list: ListKind) =>
    view.focus?.kind === 'list' && view.focus.list === list
      ? go({ focus: null, drill: view.drill })
      : go({ focus: { kind: 'list', list }, drill: view.drill });

  const body = (
    <div className="knowledge-view">
      <div className="knowledge-toolbar">
        <div className="knowledge-control-row" role="group" aria-label={t('toolbar.explore')}>
          <label className="knowledge-field knowledge-search-field">
            <span className="knowledge-field-label">{t('toolbar.search')}</span>
            <span className="map-search">
              <Search size={16} aria-hidden="true" />
              <input
                type="search"
                aria-label={mode === 'graph' ? t('view.searchGraph') : t('view.searchMap')}
                placeholder={mode === 'graph' ? t('view.findGraph') : t('view.findMap')}
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
              {found && <small>{t('view.found', { count: foundCount(found) })}</small>}
            </span>
          </label>
          {mode === 'graph' && !past && unifiedRead && (
            <>
              <label className="knowledge-field">
                <span className="knowledge-field-label">{t('projectGraph.origin')}</span>
                <Select
                  aria-label={t('projectGraph.origin')}
                  value={origin}
                  onChange={(event) => {
                    setOrigin(event.target.value);
                    setHistory([{ focus: null, drill: null }]);
                    setModel(false);
                  }}
                >
                  <option value="">{t('projectGraph.allOrigins')}</option>
                  <option value="document">{t('projectGraph.documentOrigin')}</option>
                  <option value="web">{t('projectGraph.webOrigin')}</option>
                  <option value="database">{t('projectGraph.databaseOrigin')}</option>
                </Select>
              </label>
              <label className="knowledge-field">
                <span className="knowledge-field-label">{t('projectGraph.perspective')}</span>
                <Select
                  aria-label={t('projectGraph.perspective')}
                  value={perspective}
                  onChange={(event) => {
                    setPerspective(event.target.value);
                    setHistory([{ focus: null, drill: null }]);
                    setModel(false);
                  }}
                >
                  <option value="business">{t('projectGraph.businessView')}</option>
                  <option value="data">{t('projectGraph.dataView')}</option>
                  <option value="api">{t('projectGraph.apiView')}</option>
                </Select>
              </label>
            </>
          )}
          <div className="knowledge-field knowledge-display-field">
            <span className="knowledge-field-label">{t('toolbar.display')}</span>
            <div
              className="knowledge-display-switch"
              role="group"
              aria-label={t('toolbar.display')}
            >
              <button
                type="button"
                aria-pressed={!model}
                aria-label={t('diorama.hide')}
                onClick={() => setModel(false)}
              >
                <MapIcon size={15} aria-hidden="true" />
                {t('toolbar.graph')}
              </button>
              <button
                type="button"
                aria-pressed={model}
                aria-label={t('diorama.show')}
                onClick={() => {
                  setModel(true);
                  if (view.drill) overview();
                }}
              >
                <Box size={15} aria-hidden="true" />
                {t('toolbar.model')}
              </button>
            </div>
          </div>
        </div>

        <div className="knowledge-summary" role="group" aria-label={t('toolbar.browse')}>
          {mode === 'graph' && !past && unifiedRead && (
            <button
              type="button"
              className="summary-chip summary-chip-all"
              aria-pressed={view.focus?.kind === 'list' && view.focus.list === 'project'}
              onClick={() => openList('project')}
            >
              <List size={15} aria-hidden="true" />
              {t('projectGraph.allKnowledge')}
            </button>
          )}
          {CHIPS[mode].map((list) => {
            const count = listCount(list, scope);
            if (!scope.tables.length && (list === 'tables' || list === 'metrics')) return null;
            if ((list === 'proposals' || list === 'reviews') && !count) return null;
            return (
              <button
                key={list}
                type="button"
                className="summary-chip"
                data-list={list}
                data-some={count > 0}
                aria-label={`${LIST_TITLE[list]} ${count}`}
                title={LIST_TITLE[list]}
                aria-pressed={view.focus?.kind === 'list' && view.focus.list === list}
                onClick={() => openList(list)}
              >
                {list === 'reviews'
                  ? t('toolbar.reviews')
                  : list === 'proposals'
                    ? t('toolbar.proposals')
                    : LIST_TITLE[list]}
                <strong>{count.toLocaleString(locale())}</strong>
              </button>
            );
          })}
          {!scope.tables.length && (
            <span className="summary-chip">
              {t('lists.relations')} <strong>{scope.snapshot.relation_types?.length ?? 0}</strong>
            </span>
          )}
        </div>

        <div className="knowledge-actions">
          <div className="knowledge-version-tools" role="group" aria-label={t('toolbar.history')}>
            {version && (
              <KnowledgeVersionPicker
                versions={versions.data ?? [version]}
                current={version.version}
                active={active.data?.version.version}
                onPick={(picked) => {
                  setAt(picked === active.data?.version.version ? null : picked);
                  setHistory([{ focus: null, drill: null }]);
                  if (versions.data?.find((v) => v.version === picked)?.status === 'candidate')
                    setTold(true);
                }}
              />
            )}
            <button
              type="button"
              className="knowledge-version-changes"
              aria-expanded={told}
              aria-haspopup="dialog"
              aria-label={
                told
                  ? t('versions.hideChanges', { ns: 'knowledge' })
                  : t('versions.changes', { ns: 'knowledge' })
              }
              onClick={() => setTold((open) => !open)}
            >
              <History size={15} aria-hidden="true" />
              {t('toolbar.changes')}
            </button>
          </div>
          <div className="knowledge-management-tools" role="group" aria-label={t('toolbar.manage')}>
            {!past && (
              <EvidenceReview
                projectId={projectId}
                canEdit={canEdit}
                label={t('toolbar.evidence')}
              />
            )}
            {!past && (
              <RejectionMemory
                projectId={projectId}
                canEdit={canEdit}
                label={t('toolbar.hidden')}
              />
            )}
            {mode === 'graph' && !past && (
              <button
                type="button"
                className="knowledge-version-changes knowledge-evaluation-open"
                aria-label={t('title', { ns: 'evaluation' })}
                onClick={() => setEvaluating(true)}
              >
                <FlaskConical size={15} aria-hidden="true" />
                {t('toolbar.evaluate')}
              </button>
            )}
            {mode === 'graph' && !past && canEdit && (
              <button
                type="button"
                className="knowledge-version-changes knowledge-refresh"
                title={t('toolbar.refreshHint')}
                disabled={rebuild.isPending}
                aria-busy={rebuild.isPending}
                onClick={() => rebuild.mutate()}
              >
                <RefreshCw
                  size={15}
                  aria-hidden="true"
                  className={rebuild.isPending ? 'spin' : undefined}
                />
                {rebuild.isPending ? t('toolbar.refreshing') : t('projectGraph.refresh')}
              </button>
            )}
          </div>
        </div>
        {!past && version && (
          <div className="knowledge-toolbar-status">
            <TranslationStatus projectId={projectId} canEdit={canEdit} />
          </div>
        )}
      </div>
      {rebuild.isError && <LoadError error={rebuild.error} onRetry={() => rebuild.mutate()} />}
      <EvaluationDialog
        projectId={projectId}
        snapshot={active.data?.snapshot}
        canEdit={canEdit}
        open={evaluating}
        onClose={() => setEvaluating(false)}
      />
      <Dialog
        open={dialogsReady && told && Boolean(active.data && version)}
        title={t('toolbar.changes')}
        onClose={() => setTold(false)}
        className="knowledge-changes-dialog"
      >
        {active.data && version && (
          <div className="knowledge-changes-content">
            <VersionChanges
              key={version.version}
              projectId={projectId}
              version={version.version}
              current={active.data.version.version}
              snapshot={knowledge.data?.snapshot}
              canEdit={canEdit}
              onSettled={() => {
                setAt(null);
                setTold(false);
              }}
            />
          </div>
        )}
      </Dialog>
      {past && active.data && version ? (
        <div className="knowledge-past" role="status">
          <History size={15} aria-hidden="true" />
          <span>
            {t(version.status === 'candidate' ? 'view.candidateNote' : 'view.pastNote', {
              version: version.version,
              current: active.data.version.version,
              tables: version.tables,
              metrics: version.valid_metrics,
              currentTables: active.data.version.tables,
              currentMetrics: active.data.version.valid_metrics,
            })}
          </span>
          <button type="button" onClick={() => setAt(null)}>
            {t('view.backToCurrent')}
          </button>
        </div>
      ) : version ? (
        <DraftBar projectId={projectId} snapshot={scope.snapshot} />
      ) : null}
      <div
        className="knowledge-body"
        data-model={model || undefined}
        data-focused={(model && Boolean(view.focus)) || undefined}
      >
        <div className="knowledge-canvas">
          {traced && shownTrace && !found && !view.drill && (
            <p className="knowledge-lit" role="status">
              <span className="knowledge-lit-dot" aria-hidden="true" />
              {t('view.litAnswer', { count: traced.count, title: shownTrace.title })}
              <button
                type="button"
                aria-label={t('view.litClear')}
                onClick={() => setShownTrace(null)}
              >
                <X size={13} aria-hidden="true" />
              </button>
            </p>
          )}
          {listed && lit && !found && !view.drill && (
            <p className="knowledge-lit" role="status">
              <span className="knowledge-lit-dot" aria-hidden="true" />
              {t(`view.lit.${listed}`, { count: lit.count })}
              <button
                type="button"
                aria-label={t('view.litClear')}
                onClick={() => go({ focus: null, drill: view.drill })}
              >
                <X size={13} aria-hidden="true" />
              </button>
            </p>
          )}
          {drilledTable ? (
            <FocusMap
              key={drilledTable.id}
              table={drilledTable}
              tables={scope.tables}
              joins={scope.joins}
              focus={view.focus}
              words={words}
              overview={mode === 'graph' ? t('view.graph') : t('view.map')}
              onFocus={focusOn}
              onDrill={(id) => drillInto({ kind: 'table', id })}
              onOverview={overview}
              onBackground={clear}
            />
          ) : drilledConcept && !drilledConcept.projectNode ? (
            <ConceptFocusMap
              key={drilledConcept.concept.name}
              info={drilledConcept}
              tables={scope.tables}
              focus={view.focus}
              onFocus={focusOn}
              onDrill={drillInto}
              onOverview={overview}
              onBackground={clear}
            />
          ) : model ? (
            <Suspense fallback={<p className="page-status">{t('view.loading')}</p>}>
              <KnowledgeDiorama
                tables={scope.tables}
                joins={scope.joins}
                metrics={scope.metrics}
                concepts={scope.snapshot.concepts ?? NO_CONCEPTS}
                waiting={{
                  concepts: listCount('reviews', scope),
                  proposals: listCount('proposals', scope),
                }}
                onTable={(id) => focusOn({ kind: 'table', id })}
              />
            </Suspense>
          ) : mode === 'graph' ? (
            <ConceptMap
              graph={mapGraph ?? scope.concepts}
              tables={scope.tables}
              documents={scope.documents}
              onOpenDocument={onOpenDocument}
              focus={view.focus}
              highlight={graphHighlight}
              recent={recentNodes}
              onFocus={focusOn}
              onDrill={drillInto}
              onBackground={clear}
            />
          ) : (
            <KnowledgeMap
              tables={scope.tables}
              joins={scope.joins}
              metrics={scope.metrics}
              terms={scope.snapshot.terms ?? []}
              focus={view.focus}
              highlight={highlight}
              onFocus={focusOn}
              onDrill={(id, focus) => drillInto({ kind: 'table', id }, focus)}
              onBackground={clear}
            />
          )}
        </div>
        <aside ref={inspector} className="knowledge-inspector" aria-label={t('view.selected')}>
          <KnowledgeInspector
            mode={mode}
            scope={scope}
            focus={view.focus}
            drill={view.drill}
            back={
              history.length > 1 ? describe(history[history.length - 2], view, scope, mode) : null
            }
            onBack={() => setHistory((steps) => steps.slice(0, -1))}
            onFocus={focusOn}
            onDrill={drillInto}
            onOpenDocument={onOpenDocument}
            search={found && !view.focus ? { words: search.trim(), found } : null}
          />
        </aside>
      </div>
    </div>
  );
  // Nothing of an earlier version is edited: without a draft, no editing shows.
  return past ? (
    body
  ) : (
    <DraftProvider projectId={projectId} canApply={canEdit}>
      {body}
    </DraftProvider>
  );
}

function InitialKnowledge({
  projectId,
  canEdit,
  hasPending,
  loading,
}: {
  projectId: string;
  canEdit: boolean;
  hasPending: boolean;
  loading: boolean;
}) {
  const { t } = useTranslation('concepts');
  const [review, setReview] = useState(false);
  return (
    <section className="knowledge-bootstrap">
      <MapIcon size={32} aria-hidden="true" />
      <h2>{t('view.documentStart')}</h2>
      <p>{t('view.documentStartHint')}</p>
      <Button disabled={loading} onClick={() => setReview(true)}>
        {t('view.reviewKnowledge')}
      </Button>
      {hasPending ? (
        <PendingReview
          projectId={projectId}
          snapshot={undefined}
          canApply={canEdit}
          open={review}
          onClose={() => setReview(false)}
        />
      ) : (
        <Dialog
          open={review}
          title={t('view.reviewKnowledge')}
          onClose={() => setReview(false)}
          className="knowledge-review-dialog"
        >
          <KnowledgeReviewInbox projectId={projectId} canEdit={canEdit} />
        </Dialog>
      )}
    </section>
  );
}
