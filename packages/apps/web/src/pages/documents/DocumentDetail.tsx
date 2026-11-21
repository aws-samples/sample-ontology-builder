import { LoadError } from '../../components/LoadError';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  ArrowRight,
  ExternalLink,
  LoaderCircle,
  RefreshCw,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import { useEffect, useState, useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import { PreparingMark } from '../../components/PreparingMark';
import { pickText } from '../../lib/display-text';
import { refetchWhile } from '../../lib/activity';
import {
  analysisStarted,
  asRead,
  documentKind,
  documentProgress,
  documentsApi,
  linkKind,
  shortIri,
  stageLabel,
  analysisWords,
  type DocumentAnalysis,
  type DocumentEntity,
  type DocumentRecord,
  type Evidence,
  type Mark,
  type Box,
  type PageAnalysis,
  type Segment,
} from '../../lib/documents';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { DraftProvider } from '../source/DraftContext';
import { PendingChanges } from '../source/PendingChanges';
import { useKnowledge } from '../source/KnowledgeView';
import { useSteward } from '../project/StewardDock';
import { DocumentViewer } from './DocumentViewer';
import { SegmentReading } from './PageReading';
import { DocumentWorking } from './DocumentWorking';
import { jobError } from '../../lib/jobs';
import { keys } from '../../lib/query-keys';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { liveInterval } from '../../lib/realtime';
import { panelId, TabList, tabId } from '../../components/Tabs';

type Tab = 'summary' | 'page' | 'entities' | 'relations' | 'statements' | 'proposals';
/** What is chosen on the right; its words light up on the left. */
type Chosen = {
  kind: 'entity' | 'relation' | 'statement' | 'proposal' | 'finding';
  id: string;
} | null;

const STATEMENT = {
  definition: 'statement.definition',
  rule: 'statement.rule',
  metric: 'statement.metric',
  fact: 'statement.fact',
} as const;

const statementKey = (kind: string) =>
  kind in STATEMENT ? STATEMENT[kind as keyof typeof STATEMENT] : undefined;

const segmentQuery = (projectId: string, documentId: string, index: number, version?: number) => ({
  queryKey: [...keys.documentPart(projectId, documentId, 'segment', index), version ?? 'legacy'],
  queryFn: async () =>
    (await documentsApi.segments(projectId, documentId, index, 1, version)).segments[0],
  staleTime: Infinity, // a segment of an analysed document does not change
});

/** The segment shown, with the ones either side fetched ahead, never the whole document. */
function useSegment(
  projectId: string,
  documentId: string,
  index: number | null,
  count: number,
  version?: number,
) {
  const queryClient = useQueryClient();
  useEffect(() => {
    if (index === null) return;
    for (const near of [index - 1, index + 1]) {
      if (near >= 0 && near < count) {
        void queryClient.prefetchQuery(segmentQuery(projectId, documentId, near, version));
      }
    }
  }, [queryClient, projectId, documentId, index, count, version]);
  return useQuery({
    ...segmentQuery(projectId, documentId, index ?? 0, version),
    enabled: index !== null,
  });
}

/** The words a choice rests on, so the viewer can go to the page they are on. */
function evidenceOf(analysis: DocumentAnalysis, chosen: Chosen): Evidence[] {
  if (!chosen) return [];
  if (chosen.kind === 'finding')
    return analysis.overview?.findings[Number(chosen.id)]?.evidence ?? [];
  if (chosen.kind === 'entity') {
    const e = analysis.entities.find((x) => x.id === chosen.id);
    return e ? [...e.mentions, ...e.attributes.map((a) => a.evidence)] : [];
  }
  if (chosen.kind === 'relation') {
    const r = analysis.relations.find((x) => x.id === chosen.id);
    return r ? [r.evidence] : [];
  }
  if (chosen.kind === 'statement') {
    const st = analysis.statements.find((x) => x.id === chosen.id);
    return st ? [st.evidence] : [];
  }
  const p = [...analysis.class_proposals, ...analysis.relation_proposals].find(
    (x) => x.name === chosen.id,
  );
  return p?.evidence ?? [];
}

/** The evidence, and an Office file's own words again on the page its rendering drew them:
 * a box there, with no place in that page's text (its words are the file's, not the page's). */
function shown(evidence: Evidence): Evidence[] {
  if (!evidence.page) return [evidence];
  const { segment, box } = evidence.page;
  return [evidence, { ...evidence, segment, box, start: 0, end: 0, page: null }];
}

/** Where a claim is best seen: the page that draws it, else where it was read. */
const seenAt = (evidence: Evidence) => evidence.page?.segment ?? evidence.segment;

function marksFor(analysis: DocumentAnalysis, chosen: Chosen): Mark[] {
  // Every mention is marked faintly, so the document shows what was read in it.
  const marks: Mark[] = analysis.entities.flatMap((e) =>
    e.mentions.flatMap(shown).map((evidence) => ({
      evidence,
      id: `entity:${e.id}`,
      active: chosen?.kind === 'entity' && chosen.id === e.id,
    })),
  );
  const lit = (evidence: Evidence, id: string) => {
    for (const each of shown(evidence)) marks.push({ evidence: each, id, active: true });
  };
  if (chosen?.kind === 'finding') {
    for (const evidence of evidenceOf(analysis, chosen)) lit(evidence, `finding:${chosen.id}`);
  }
  if (chosen?.kind === 'entity') {
    const entity = analysis.entities.find((e) => e.id === chosen.id);
    entity?.attributes.forEach((a) => lit(a.evidence, `entity:${entity.id}`));
  }
  if (chosen?.kind === 'relation') {
    const relation = analysis.relations.find((r) => r.id === chosen.id);
    if (relation) lit(relation.evidence, `relation:${relation.id}`);
  }
  if (chosen?.kind === 'statement') {
    const statement = analysis.statements.find((s) => s.id === chosen.id);
    if (statement) lit(statement.evidence, `statement:${statement.id}`);
  }
  if (chosen?.kind === 'proposal') {
    const proposal = [...analysis.class_proposals, ...analysis.relation_proposals].find(
      (p) => p.name === chosen.id,
    );
    proposal?.evidence.forEach((e) => lit(e, `proposal:${proposal.name}`));
  }
  return marks;
}

export function DocumentDetail({
  projectId,
  documentId,
  canEdit,
  onBack,
  closeable = false,
  usage,
}: {
  projectId: string;
  documentId: string;
  canEdit: boolean;
  onBack: () => void;
  /** Beside the list, as a panel of its own: it closes rather than going back. */
  closeable?: boolean;
  usage?: { source_id: string; source_name: string }[];
}) {
  const { t } = useTranslation('documents');
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const [tab, setTab] = useState<Tab>('summary');
  const [sourceFocused, setSourceFocused] = useState(false);
  const [chosen, setChosen] = useState<Chosen>(null);
  const openSteward = useSteward();
  const [confirming, setConfirming] = useState(false);
  // While it is analysed, the analysis before is put away, until asked for.
  const [showPrevious, setShowPrevious] = useState(false);
  const live = useRealtimeQuery(
    projectId,
    'document',
    keys.document(projectId, documentId),
    documentId,
  );
  const doc = useQuery({
    queryKey: keys.document(projectId, documentId),
    queryFn: async () => asRead(await documentsApi.get(projectId, documentId)),
    refetchInterval: (query) => {
      const running =
        query.state.data?.status === 'processing' || query.state.data?.status === 'uploaded';
      return liveInterval(live, running, refetchWhile(running));
    },
  });
  const analysed = doc.data?.analysis_version !== null && doc.data?.analysis_version !== undefined;
  const contentVersion =
    doc.data?.content_version != null ? (doc.data.analysis_version ?? undefined) : undefined;
  const outline = useQuery({
    queryKey: keys.documentPart(projectId, documentId, 'outline', doc.data?.analysis_version),
    queryFn: () => documentsApi.outline(projectId, documentId, contentVersion),
    enabled: analysed,
    retry: false,
  });
  const [page, setPageState] = useState<number | null>(null);
  // A figure of the page shown that its reading pointed out; cleared with the page.
  const [figure, setFigure] = useState<Box | undefined>();
  const setPage = (next: number | null) => {
    setPageState(next);
    setFigure(undefined);
  };
  const items = outline.data?.items ?? [];
  // Open where the analysis found something, or at the start.
  const at = page ?? items.find((i) => i.evidence > 0)?.index ?? items[0]?.index ?? null;
  const segment = useSegment(projectId, documentId, at, items.length, contentVersion);
  const analysis = useQuery({
    queryKey: keys.documentPart(projectId, documentId, 'analysis', doc.data?.analysis_version),
    queryFn: () => documentsApi.analysis(projectId, documentId, contentVersion),
    enabled: analysed,
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: keys.documents(projectId) });
    void queryClient.invalidateQueries({ queryKey: keys.document(projectId, documentId) });
  };
  const reanalyze = useMutation({
    mutationFn: (instructions: string) =>
      documentsApi.reanalyze(projectId, documentId, instructions),
    // Started: it is running from now, shown so at once and read until it settles,
    // whatever a trailing read says.
    onSuccess: (answered) => {
      if (doc.data) analysisStarted(doc.data);
      const running = asRead(answered);
      queryClient.setQueryData(keys.document(projectId, documentId), running);
      queryClient.setQueryData<{ documents: DocumentRecord[] }>(
        keys.documents(projectId),
        (list) =>
          // Merged: the list's own fields (its connections, its place in line) stay.
          list && {
            documents: list.documents.map((d) => (d.id === running.id ? { ...d, ...running } : d)),
          },
      );
      setAsking(false);
      refresh();
    },
  });
  // Analyzing again first asks what to look for this time (optional).
  const [asking, setAsking] = useState(false);
  const [instructions, setInstructions] = useState('');
  const remove = useMutation({
    mutationFn: () => documentsApi.remove(projectId, documentId),
    onSuccess: () => {
      refresh();
      onBack();
    },
  });
  const openFile = async () => {
    const file = await documentsApi.file(projectId, documentId);
    window.open(file.url, '_blank', 'noopener');
  };

  if (!doc.data) {
    return (
      <div className="document-detail-loading">
        {closeable && (
          <button
            type="button"
            className="document-panel-close"
            aria-label={t('detail.close')}
            onClick={onBack}
          >
            <X size={17} aria-hidden="true" />
          </button>
        )}
        {doc.isError ? (
          <LoadError error={doc.error} onRetry={() => void doc.refetch()} />
        ) : (
          <div role="status">
            <LoaderCircle size={22} aria-hidden="true" />
            <p>{t('detail.loading')}</p>
          </div>
        )}
      </div>
    );
  }
  const d = doc.data;
  const working = d.status === 'processing' || d.status === 'uploaded';
  const choose = (next: Chosen, to?: Tab) => {
    setChosen(next);
    if (to) setTab(to);
    // A claim on another page takes the viewer there.
    const where = analysis.data ? evidenceOf(analysis.data, next) : [];
    if (where.length && !where.some((e) => e.segment === at || seenAt(e) === at))
      setPage(seenAt(where[0]));
  };

  return (
    <div className="document-detail">
      <header className="document-head">
        {closeable ? (
          <button
            type="button"
            className="document-panel-close"
            aria-label={t('detail.close')}
            onClick={onBack}
          >
            <X size={17} aria-hidden="true" />
          </button>
        ) : (
          <button type="button" className="sources-modal-back" onClick={onBack}>
            <ArrowLeft size={15} aria-hidden="true" />
            {t('detail.backToList')}
          </button>
        )}
        <div className="document-title">
          <h3>{d.name}</h3>
          <span className="document-status" data-status={d.status}>
            {working && <span className="activity-dot" aria-hidden="true" />}
            {documentProgress(d)}
          </span>
        </div>
        <p className="document-meta">
          {t('detail.meta', { kind: documentKind(d), segments: d.segments })}
          {analysis.data &&
            t('detail.metaAnalysis', {
              version: analysis.data.version,
              knowledge: analysis.data.knowledge_version ?? '—',
              model: analysis.data.model,
            })}
        </p>
        {usage && (
          <p className="document-purpose-note">
            {t('list.connectionMaterial', {
              name: usage.map((c) => c.source_name).join(' · ') || t('list.unconnected'),
            })}{' '}
            · {t('detail.usedForConnection')}
          </p>
        )}
        {d.source && (
          <p className="document-purpose-note">
            {d.source.path} · {t('collection.managedDocument')}
          </p>
        )}
        <div className="document-actions">
          <Button variant="secondary" onClick={() => void openFile()}>
            <ExternalLink size={14} aria-hidden="true" />
            {t('detail.openOriginal')}
          </Button>
          {canEdit && (
            <>
              <Button
                variant="secondary"
                aria-expanded={asking}
                disabled={working || reanalyze.isPending || !!d.source}
                onClick={() => {
                  // Start from what the current analysis was asked to look for.
                  if (!asking) setInstructions(d.instructions ?? '');
                  setAsking(!asking);
                }}
              >
                <RefreshCw size={14} aria-hidden="true" />
                {t('detail.reanalyze')}
              </Button>
              {confirming ? (
                <Button
                  variant="secondary"
                  className="document-delete"
                  onClick={() => remove.mutate()}
                  disabled={remove.isPending || working || usage !== undefined || !!d.source}
                >
                  <Trash2 size={14} aria-hidden="true" />
                  {t('detail.confirmDelete')}
                </Button>
              ) : (
                <Button
                  variant="secondary"
                  disabled={working || usage !== undefined || !!d.source}
                  title={usage ? t('detail.usedForConnection') : undefined}
                  onClick={() => setConfirming(true)}
                >
                  <Trash2 size={14} aria-hidden="true" />
                  {t('detail.delete')}
                </Button>
              )}
            </>
          )}
          {analysis.data && (
            <Button
              variant="secondary"
              className="document-discuss"
              title={t('analysis.discussNote')}
              onClick={() =>
                openSteward({
                  about: { kind: 'document', id: documentId, title: d.name },
                  seed: t('detail.stewardSeed'),
                })
              }
            >
              <Sparkles size={15} aria-hidden="true" />
              {t('analysis.discussTitle')}
            </Button>
          )}
        </div>
        {asking && (
          <form
            className="document-reanalysis"
            onSubmit={(event) => {
              event.preventDefault();
              reanalyze.mutate(instructions);
            }}
          >
            <label>
              <span>{t('detail.instructions')}</span>
              <textarea
                value={instructions}
                maxLength={2000}
                rows={3}
                placeholder={t('detail.instructionsHint')}
                onChange={(event) => setInstructions(event.target.value)}
              />
            </label>
            <div className="document-reanalysis-actions">
              <Button variant="ghost" onClick={() => setAsking(false)}>
                {t('detail.cancel')}
              </Button>
              <Button type="submit" disabled={reanalyze.isPending}>
                <RefreshCw size={14} aria-hidden="true" />
                {t('detail.reanalyzeStart')}
              </Button>
            </div>
          </form>
        )}
        {(reanalyze.isError || remove.isError) && (
          <p className="form-error" role="alert">
            {(reanalyze.error ?? remove.error)?.message}
          </p>
        )}
      </header>

      {working && (
        // Where its results would be, while it is analysed: how far it has come.
        <DocumentWorking
          doc={d}
          previous={analysed}
          showingPrevious={showPrevious}
          onShowPrevious={() => setShowPrevious((v) => !v)}
        />
      )}
      {d.status === 'failed' && (
        <div className="document-failed" role="alert">
          <strong>
            {d.stage ? t('detail.failedAt', { stage: stageLabel(d.stage) }) : t('detail.failed')}
          </strong>
          <pre>{jobError(d.error)}</pre>
        </div>
      )}

      {analysed && outline.isError && (
        <div className="document-note" role="status">
          <strong>{t('detail.legacyTitle')}</strong>
          <span>{t('detail.legacyBody')}</span>
        </div>
      )}
      {(!working || showPrevious) && analysis.data && outline.data && at !== null && (
        <div className="document-body" data-source-focused={sourceFocused || undefined}>
          <DocumentViewer
            projectId={projectId}
            documentId={documentId}
            version={contentVersion}
            outline={items}
            at={at}
            segment={segment.data}
            mediaType={d.media_type}
            marks={marksFor(analysis.data, chosen)}
            sourceFocused={sourceFocused}
            onFocusSource={() => setSourceFocused((value) => !value)}
            onGo={setPage}
            figure={figure}
            onPick={(id) => {
              setSourceFocused(false);
              const [kind, rest] = id.split(':') as [NonNullable<Chosen>['kind'], string];
              choose({ kind, id: rest }, kind === 'entity' ? 'entities' : undefined);
            }}
          />
          <aside
            hidden={sourceFocused}
            className="knowledge-inspector document-analysis"
            aria-label={t('detail.analysisResult')}
          >
            <Analysis
              projectId={projectId}
              documentId={documentId}
              analysis={analysis.data}
              pageAnalysis={segment.data?.analysis}
              pageSegment={segment.data}
              version={contentVersion}
              onShowFigure={(box) => {
                setFigure(box);
                setSourceFocused(false);
              }}
              snapshot={knowledge.data?.snapshot}
              canEdit={canEdit}
              tab={tab}
              chosen={chosen}
              onTab={setTab}
              onChoose={choose}
            />
          </aside>
        </div>
      )}
    </div>
  );
}

function Analysis({
  projectId,
  documentId,
  analysis,
  pageAnalysis,
  pageSegment,
  version,
  onShowFigure,
  snapshot,
  canEdit,
  tab,
  chosen,
  onTab,
  onChoose,
}: {
  projectId: string;
  documentId: string;
  analysis: DocumentAnalysis;
  pageAnalysis?: PageAnalysis | null;
  pageSegment?: Segment;
  version?: number;
  onShowFigure?: (box: Box) => void;
  snapshot: KnowledgeSnapshot | undefined;
  canEdit: boolean;
  tab: Tab;
  chosen: Chosen;
  onTab: (tab: Tab) => void;
  onChoose: (chosen: Chosen, tab?: Tab) => void;
}) {
  const { t } = useTranslation('documents');
  const tabsId = useId();
  const conceptLabel = (name: string) =>
    snapshot?.concepts?.find((c) => c.name === name)?.label ??
    analysis.class_proposals.find((c) => c.name === name)?.label ??
    name;
  const relationLabel = (name: string) =>
    snapshot?.relation_types?.find((r) => r.name === name)?.label ??
    snapshot?.concept_relations?.find((r) => r.id === name)?.label ??
    analysis.relation_proposals.find((r) => r.name === name)?.label ??
    name;
  const entity = (id: string) => analysis.entities.find((e) => e.id === id);
  const proposals = analysis.class_proposals.length + analysis.relation_proposals.length;
  const legacySchema =
    analysis.model.startsWith('source-context-') &&
    /^(?:스키마 설명 자료\s*)+$/.test(analysis.summary.trim());
  const schemaDocument = legacySchema || (analysis.overview?.schema_tables ?? 0) > 0;
  const summary = pickText(
    analysisWords(analysis, { description: analysis.summary }, analysis.summary_i18n),
  );
  const tabs: { tab: Tab; title: string; count?: number }[] = [
    { tab: 'summary', title: t('analysis.tabs.summary') },
    { tab: 'page', title: t('analysis.tabs.page') },
    { tab: 'entities', title: t('analysis.tabs.entities'), count: analysis.entities.length },
    { tab: 'relations', title: t('analysis.tabs.relations'), count: analysis.relations.length },
    { tab: 'statements', title: t('analysis.tabs.statements'), count: analysis.statements.length },
    { tab: 'proposals', title: t('analysis.tabs.proposals'), count: proposals },
  ];
  const isChosen = (kind: NonNullable<Chosen>['kind'], id: string) =>
    chosen?.kind === kind && chosen.id === id;

  // Entities by what they are: the data's concepts first, proposed kinds after.
  const groups = new Map<string, DocumentEntity[]>();
  for (const e of [...analysis.entities].sort(
    (a, b) => Number(a.proposed_concept) - Number(b.proposed_concept),
  )) {
    groups.set(e.concept, [...(groups.get(e.concept) ?? []), e]);
  }

  return (
    <div className="inspector">
      <TabList
        className="inspector-tabs"
        label={t('analysis.tablist')}
        idBase={tabsId}
        tabs={tabs.map((item) => item.tab)}
        value={tab}
        onChange={onTab}
        render={(key) => {
          const item = tabs.find((each) => each.tab === key)!;
          return (
            <>
              {item.title}
              {item.count !== undefined && <span>{item.count}</span>}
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
        {tab === 'page' &&
          (pageAnalysis && pageSegment ? (
            <SegmentReading
              projectId={projectId}
              documentId={documentId}
              segment={pageSegment}
              version={version}
              onShowFigure={onShowFigure}
            />
          ) : (
            <p className="inspector-lead">{t('reading.noAnalysis')}</p>
          ))}
        {tab === 'summary' && (
          <>
            <p className="inspector-lead">
              {legacySchema
                ? t('analysis.schemaLegacySummary')
                : analysis.overview?.findings.length
                  ? analysis.overview.purpose
                  : summary.description}
              {!legacySchema && !analysis.overview?.findings.length && (
                <PreparingMark picked={summary} />
              )}
            </p>
            {analysis.overview && (
              <dl className="inspector-facts">
                <div>
                  <dt>{t('analysis.documentType')}</dt>
                  <dd>{analysis.overview.document_type || t('analysis.none')}</dd>
                </div>
                {analysis.overview.schema_tables > 0 && (
                  <div>
                    <dt>{t('analysis.schemaStructure')}</dt>
                    <dd>
                      {t('analysis.schemaCounts', {
                        tables: analysis.overview.schema_tables,
                        fields: analysis.overview.schema_fields,
                      })}
                    </dd>
                    <details>
                      <summary>{t('analysis.schemaNames')}</summary>
                      <ul>
                        {analysis.overview.schema_names.map((name, i) => (
                          <li key={`${i}:${name}`}>{name}</li>
                        ))}
                      </ul>
                    </details>
                  </div>
                )}
                {!!analysis.overview.topics.length && (
                  <div>
                    <dt>{t('analysis.topics')}</dt>
                    <dd>{analysis.overview.topics.join(' · ')}</dd>
                  </div>
                )}
              </dl>
            )}
            {analysis.quality && (
              <section className="document-reading-quality" data-state={analysis.quality.state}>
                <strong>{t(`analysis.quality.${analysis.quality.state}`)}</strong>
                <p>{t('analysis.readingCounts', analysis.quality)}</p>
                {analysis.quality.notes.map((note, i) => (
                  <p key={i}>{note}</p>
                ))}
                {!!analysis.quality.issues.length && (
                  <details>
                    <summary>
                      {t('analysis.readingIssues', { count: analysis.quality.issues.length })}
                    </summary>
                    <ul>
                      {analysis.quality.issues.map((issue, i) => (
                        <li key={i}>{issue}</li>
                      ))}
                    </ul>
                  </details>
                )}
              </section>
            )}
            {!!analysis.overview?.findings.length && (
              <section>
                <h5>{t('analysis.groundedFindings')}</h5>
                <ul className="item-list">
                  {analysis.overview.findings.map((finding, index) => (
                    <li key={index} className="item" data-open={isChosen('finding', String(index))}>
                      <button
                        className="item-head"
                        type="button"
                        onClick={() => onChoose({ kind: 'finding', id: String(index) })}
                      >
                        <span>{finding.text}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <dl className="inspector-facts">
              {(!schemaDocument || analysis.entities.length > 0) && (
                <div>
                  <dt>{t('analysis.linkedEntities')}</dt>
                  <dd>
                    {t('analysis.linkedCount', {
                      linked: analysis.entities.filter((e) =>
                        ['data', 'model', 'term'].includes(linkKind(e.link)),
                      ).length,
                      total: analysis.entities.length,
                    })}
                  </dd>
                </div>
              )}
              {(!schemaDocument || proposals > 0) && (
                <div>
                  <dt>{t('analysis.proposedTitle')}</dt>
                  <dd>
                    {t('analysis.proposedCount', {
                      concepts: analysis.class_proposals.length,
                      relations: analysis.relation_proposals.length,
                    })}
                    <span className="inspector-note">{t('analysis.proposedNote')}</span>
                  </dd>
                </div>
              )}
              {analysis.rejected.length > 0 && (
                <div>
                  <dt>{t('analysis.rejected')}</dt>
                  <dd>
                    {analysis.rejected.map((r) => (
                      <span key={r} className="inspector-note">
                        {r}
                      </span>
                    ))}
                  </dd>
                </div>
              )}
              <div>
                <dt>{t('analysis.analysisTitle')}</dt>
                <dd>
                  <span className="inspector-note">
                    {t('analysis.readWith', {
                      model: analysis.model,
                      prompt: analysis.prompt_version,
                      knowledge: analysis.knowledge_version ?? '—',
                    })}
                  </span>
                </dd>
              </div>
            </dl>
          </>
        )}

        {tab === 'entities' &&
          [...groups].map(([concept, entities]) => (
            <section key={concept} className="item-group">
              <h5>
                {conceptLabel(concept)} <span>{entities.length}</span>
                {entities[0].proposed_concept && (
                  <em className="tag warning">{t('analysis.newConceptTag')}</em>
                )}
              </h5>
              <ul className="item-list">
                {entities.map((e) => {
                  const kind = linkKind(e.link);
                  const open = isChosen('entity', e.id);
                  return (
                    <li key={e.id} className="item" data-open={open}>
                      <button
                        type="button"
                        className="item-head"
                        aria-expanded={open}
                        onClick={() => onChoose(open ? null : { kind: 'entity', id: e.id })}
                      >
                        <span>
                          <strong>{e.name}</strong>
                          <small>
                            {t('analysis.mentions', { count: e.mentions.length })}
                            {e.aliases.length > 0 && ` · ${e.aliases.join(', ')}`}
                          </small>
                        </span>
                        <span className="document-link" data-kind={kind}>
                          {t(`link.${kind}.label`)}
                        </span>
                      </button>
                      {open && (
                        <div className="item-body">
                          <dl className="item-facts">
                            <div>
                              <dt>{t('analysis.thisEntity')}</dt>
                              <dd>
                                <code>
                                  {e.link.iri ? shortIri(e.link.iri) : t('analysis.none')}
                                </code>
                              </dd>
                            </div>
                            <div>
                              <dt>{t('analysis.foundBy')}</dt>
                              <dd>
                                {t(`link.${kind}.note`)}
                                {e.link.reason && (
                                  <span className="inspector-note">{e.link.reason}</span>
                                )}
                              </dd>
                            </div>
                            {e.link.candidates.length > 0 && (
                              <div>
                                <dt>{t('analysis.candidates')}</dt>
                                <dd>
                                  {e.link.candidates.map((c) => (
                                    <code key={c}>{shortIri(c)}</code>
                                  ))}
                                </dd>
                              </div>
                            )}
                            {e.attributes.map((a) => (
                              <div key={`${a.name}:${a.value}`}>
                                <dt>{a.name}</dt>
                                <dd>{a.value}</dd>
                              </div>
                            ))}
                          </dl>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}

        {tab === 'relations' &&
          (analysis.relations.length ? (
            <ul className="item-list">
              {analysis.relations.map((r) => (
                <li key={r.id} className="item" data-open={isChosen('relation', r.id)}>
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onChoose({ kind: 'relation', id: r.id })}
                  >
                    <span>
                      <strong className="document-relation">
                        {entity(r.subject)?.name ?? r.subject}
                        <em>
                          {r.label || relationLabel(r.predicate)}
                          <ArrowRight size={12} aria-hidden="true" />
                        </em>
                        {entity(r.object)?.name ?? r.object}
                      </strong>
                      <small>“{r.evidence.quote}”</small>
                    </span>
                    {r.proposed_predicate && (
                      <span className="tag warning">{t('analysis.newRelationTag')}</span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="inspector-note">{t('analysis.noRelations')}</p>
          ))}

        {tab === 'statements' && (
          <ul className="item-list">
            {analysis.statements.map((s) => {
              const said = pickText(
                analysisWords(analysis, { label: s.term, description: s.text }, s.i18n),
              );
              return (
                <li key={s.id} className="item" data-open={isChosen('statement', s.id)}>
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onChoose({ kind: 'statement', id: s.id })}
                  >
                    <span>
                      <strong>
                        <em className="tag" data-kind={s.kind}>
                          {statementKey(s.kind) && t(statementKey(s.kind)!)}
                        </em>{' '}
                        {said.label}
                      </strong>
                      <small lang={said.language}>{said.description}</small>
                      <PreparingMark picked={said} />
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}

        {tab === 'proposals' && (
          <>
            <p className="inspector-note">{t('analysis.proposalsIntro')}</p>
            <ul className="item-list">
              {analysis.class_proposals.map((p) => {
                const said = pickText(
                  analysisWords(analysis, { label: p.label, description: p.description }, p.i18n),
                );
                return (
                  <li
                    key={p.name}
                    className="item proposal"
                    data-open={isChosen('proposal', p.name)}
                  >
                    <button
                      type="button"
                      className="item-head"
                      onClick={() => onChoose({ kind: 'proposal', id: p.name })}
                    >
                      <span>
                        <small className="proposal-kind">{t('analysis.newConcept')}</small>
                        <strong>
                          {said.label} <code>{p.name}</code>
                        </strong>
                        {said.description && <small>{said.description}</small>}
                        <PreparingMark picked={said} />
                      </span>
                    </button>
                  </li>
                );
              })}
              {analysis.relation_proposals.map((p) => (
                <li key={p.name} className="item proposal" data-open={isChosen('proposal', p.name)}>
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onChoose({ kind: 'proposal', id: p.name })}
                  >
                    <span>
                      <small className="proposal-kind">{t('analysis.newRelation')}</small>
                      <strong className="document-relation">
                        {conceptLabel(p.domain)}
                        <em>
                          {pickText(analysisWords(analysis, { label: p.label }, p.i18n)).label}
                          <ArrowRight size={12} aria-hidden="true" />
                        </em>
                        {conceptLabel(p.range)}
                      </strong>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            {snapshot && (
              <DraftProvider projectId={projectId} canApply={canEdit}>
                <PendingChanges
                  projectId={projectId}
                  snapshot={snapshot}
                  origin={`document:${documentId}`}
                  title={t('analysis.pendingTitle')}
                />
              </DraftProvider>
            )}
          </>
        )}
      </div>
    </div>
  );
}
