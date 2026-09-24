import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ArrowRight, ExternalLink, RefreshCw, Sparkles, Trash2, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Button } from '../../components/Button';
import { refetchWhile } from '../../lib/activity';
import {
  STAGE,
  documentKind,
  documentProgress,
  documentsApi,
  linkKind,
  linkReason,
  shortIri,
  type DocumentAnalysis,
  type DocumentEntity,
  type DocumentStage,
  type Evidence,
} from '../../lib/documents';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { DraftProvider, PendingChanges } from '../source/KnowledgeEditor';
import { useKnowledge } from '../source/KnowledgeView';
import { StewardChat } from '../project/StewardChat';
import { DocumentViewer, type Mark } from './DocumentViewer';

type Tab = 'summary' | 'entities' | 'relations' | 'statements' | 'proposals';
/** What is chosen on the right; its words light up on the left. */
type Chosen = { kind: 'entity' | 'relation' | 'statement' | 'proposal'; id: string } | null;

const STAGES: DocumentStage[] = ['prepare', 'extract', 'resolve', 'publish'];

const STATEMENT: Record<string, string> = {
  definition: '정의',
  rule: '규칙',
  metric: '지표',
  fact: '사실',
};

const LINK: Record<ReturnType<typeof linkKind>, { label: string; note: string }> = {
  data: { label: '데이터로 확인', note: '문서의 값이 데이터의 값과 같습니다' },
  model: {
    label: '모델이 읽고 데이터로 확인',
    note: '문서에 적힌 이름을 모델이 알려진 이름으로 읽었고, 그 값이 데이터에 있습니다',
  },
  term: { label: '배운 용어', note: '프로젝트에서 정한 용어로 찾았습니다' },
  document: { label: '문서에만 있음', note: '데이터에서 같은 개체를 찾지 못했습니다' },
  none: { label: '잇지 못함', note: '어느 개체인지 정하지 못했습니다' },
};

const segmentQuery = (projectId: string, documentId: string, index: number) => ({
  queryKey: ['document-segment', projectId, documentId, index],
  queryFn: async () => (await documentsApi.segments(projectId, documentId, index, 1)).segments[0],
  staleTime: Infinity, // a segment of an analysed document does not change
});

/** The segment shown, with the ones either side fetched ahead, never the whole document. */
function useSegment(projectId: string, documentId: string, index: number | null, count: number) {
  const queryClient = useQueryClient();
  useEffect(() => {
    if (index === null) return;
    for (const near of [index - 1, index + 1]) {
      if (near >= 0 && near < count) {
        void queryClient.prefetchQuery(segmentQuery(projectId, documentId, near));
      }
    }
  }, [queryClient, projectId, documentId, index, count]);
  return useQuery({
    ...segmentQuery(projectId, documentId, index ?? 0),
    enabled: index !== null,
  });
}

/** The words a choice rests on, so the viewer can go to the page they are on. */
function evidenceOf(analysis: DocumentAnalysis, chosen: Chosen): Evidence[] {
  if (!chosen) return [];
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

function marksFor(analysis: DocumentAnalysis, chosen: Chosen): Mark[] {
  // Every mention is marked faintly, so the document shows what was read in it.
  const marks: Mark[] = analysis.entities.flatMap((e) =>
    e.mentions.map((evidence) => ({
      evidence,
      id: `entity:${e.id}`,
      active: chosen?.kind === 'entity' && chosen.id === e.id,
    })),
  );
  const lit = (evidence: Evidence, id: string) => marks.push({ evidence, id, active: true });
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
}: {
  projectId: string;
  documentId: string;
  canEdit: boolean;
  onBack: () => void;
  /** Beside the list, as a panel of its own: it closes rather than going back. */
  closeable?: boolean;
}) {
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const [tab, setTab] = useState<Tab>('summary');
  const [chosen, setChosen] = useState<Chosen>(null);
  const [talking, setTalking] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const doc = useQuery({
    queryKey: ['document', projectId, documentId],
    queryFn: () => documentsApi.get(projectId, documentId),
    refetchInterval: (query) =>
      refetchWhile(
        query.state.data?.status === 'processing' || query.state.data?.status === 'uploaded',
      ),
  });
  const analysed = doc.data?.analysis_version !== null && doc.data?.analysis_version !== undefined;
  const outline = useQuery({
    queryKey: ['document-outline', projectId, documentId, doc.data?.analysis_version],
    queryFn: () => documentsApi.outline(projectId, documentId),
    enabled: analysed,
    retry: false,
  });
  const [page, setPage] = useState<number | null>(null);
  const items = outline.data?.items ?? [];
  // Open where the analysis found something, or at the start.
  const at = page ?? items.find((i) => i.evidence > 0)?.index ?? items[0]?.index ?? null;
  const segment = useSegment(projectId, documentId, at, doc.data?.segments ?? 0);
  const analysis = useQuery({
    queryKey: ['document-analysis', projectId, documentId, doc.data?.analysis_version],
    queryFn: () => documentsApi.analysis(projectId, documentId),
    enabled: analysed,
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['documents', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['document', projectId, documentId] });
  };
  const reanalyze = useMutation({
    mutationFn: () => documentsApi.reanalyze(projectId, documentId),
    onSuccess: refresh,
  });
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
    return <p className="page-status">{doc.isError ? doc.error.message : '문서를 불러오는 중'}</p>;
  }
  const d = doc.data;
  const working = d.status === 'processing' || d.status === 'uploaded';
  const choose = (next: Chosen, to?: Tab) => {
    setChosen(next);
    if (to) setTab(to);
    // A claim on another page takes the viewer there.
    const where = analysis.data ? evidenceOf(analysis.data, next) : [];
    if (where.length && !where.some((e) => e.segment === at)) setPage(where[0].segment);
  };

  return (
    <div className="document-detail">
      <header className="document-head">
        {closeable ? (
          <button
            type="button"
            className="document-panel-close"
            aria-label="문서 닫기"
            onClick={onBack}
          >
            <X size={17} aria-hidden="true" />
          </button>
        ) : (
          <button type="button" className="sources-modal-back" onClick={onBack}>
            <ArrowLeft size={15} aria-hidden="true" />
            문서 목록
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
          {documentKind(d)} · 조각 {d.segments}
          {analysis.data &&
            ` · 분석 v${analysis.data.version} (지식 v${analysis.data.knowledge_version ?? '—'} 기준, ${analysis.data.model})`}
        </p>
        <div className="document-actions">
          <Button variant="secondary" onClick={() => void openFile()}>
            <ExternalLink size={14} aria-hidden="true" />
            원본 열기
          </Button>
          {canEdit && (
            <>
              <Button
                variant="secondary"
                disabled={working || reanalyze.isPending}
                onClick={() => reanalyze.mutate()}
              >
                <RefreshCw size={14} aria-hidden="true" />
                다시 분석
              </Button>
              {confirming ? (
                <Button
                  variant="secondary"
                  className="document-delete"
                  onClick={() => remove.mutate()}
                  disabled={remove.isPending}
                >
                  <Trash2 size={14} aria-hidden="true" />
                  원문·분석·그래프에서 모두 지우기
                </Button>
              ) : (
                <Button variant="secondary" onClick={() => setConfirming(true)}>
                  <Trash2 size={14} aria-hidden="true" />
                  삭제
                </Button>
              )}
            </>
          )}
        </div>
        {(reanalyze.isError || remove.isError) && (
          <p className="form-error" role="alert">
            {(reanalyze.error ?? remove.error)?.message}
          </p>
        )}
      </header>

      {working && (
        <ol className="document-stages" aria-label="분석 단계">
          {STAGES.map((stage) => {
            const at = STAGES.indexOf(d.stage ?? 'prepare');
            const here = STAGES.indexOf(stage);
            return (
              <li key={stage} data-state={here < at ? 'done' : here === at ? 'now' : 'next'}>
                {STAGE[stage]}
                {stage === 'extract' && here === at && d.segments > 0 && (
                  <small>
                    {d.extracted}/{d.segments}
                  </small>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {d.status === 'failed' && (
        <div className="document-failed" role="alert">
          <strong>분석하지 못했습니다{d.stage ? ` (${STAGE[d.stage]})` : ''}</strong>
          <pre>{d.error}</pre>
        </div>
      )}

      {analysed && outline.isError && (
        <div className="document-note" role="status">
          <strong>이 문서는 이전 방식으로 분석되어 쪽 목록이 없습니다.</strong>
          <span>다시 분석하면 쪽별로 넘겨 보고, 쪽마다 AI가 읽은 내용을 볼 수 있습니다.</span>
        </div>
      )}
      {analysis.data && outline.data && at !== null && (
        <div className="document-body">
          <DocumentViewer
            projectId={projectId}
            documentId={documentId}
            outline={items}
            at={at}
            segment={segment.data}
            mediaType={d.media_type}
            marks={marksFor(analysis.data, chosen)}
            onGo={setPage}
            onPick={(id) => {
              const [kind, rest] = id.split(':') as [NonNullable<Chosen>['kind'], string];
              choose({ kind, id: rest }, kind === 'entity' ? 'entities' : undefined);
            }}
          />
          {talking ? (
            <StewardChat
              projectId={projectId}
              start={{
                about: { kind: 'document', id: documentId, title: d.name },
                seed: '이 문서의 제안을 검토해 줘. ',
              }}
              canEdit={canEdit}
              embedded
              onClose={() => setTalking(false)}
            />
          ) : (
            <aside className="knowledge-inspector document-analysis" aria-label="분석 결과">
              <Analysis
                projectId={projectId}
                documentId={documentId}
                analysis={analysis.data}
                snapshot={knowledge.data?.snapshot}
                canEdit={canEdit}
                tab={tab}
                chosen={chosen}
                onTab={setTab}
                onChoose={choose}
                onDiscuss={() => setTalking(true)}
              />
            </aside>
          )}
        </div>
      )}
    </div>
  );
}

function Analysis({
  projectId,
  documentId,
  analysis,
  snapshot,
  canEdit,
  tab,
  chosen,
  onTab,
  onChoose,
  onDiscuss,
}: {
  projectId: string;
  documentId: string;
  analysis: DocumentAnalysis;
  snapshot: KnowledgeSnapshot | undefined;
  canEdit: boolean;
  tab: Tab;
  chosen: Chosen;
  onTab: (tab: Tab) => void;
  onChoose: (chosen: Chosen, tab?: Tab) => void;
  /** Talks the proposals through with the knowledge steward. */
  onDiscuss: () => void;
}) {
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
  const tabs: { tab: Tab; title: string; count?: number }[] = [
    { tab: 'summary', title: '요약' },
    { tab: 'entities', title: '개체', count: analysis.entities.length },
    { tab: 'relations', title: '관계', count: analysis.relations.length },
    { tab: 'statements', title: '정의·규칙', count: analysis.statements.length },
    { tab: 'proposals', title: '제안', count: proposals },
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
      <div className="inspector-tabs" role="tablist" aria-label="문서 분석">
        {tabs.map((t) => (
          <button
            key={t.tab}
            type="button"
            role="tab"
            aria-selected={tab === t.tab}
            onClick={() => onTab(t.tab)}
          >
            {t.title}
            {t.count !== undefined && <span>{t.count}</span>}
          </button>
        ))}
      </div>
      <div role="tabpanel" className="inspector-panel">
        {tab === 'summary' && (
          <>
            <p className="inspector-lead">{analysis.summary}</p>
            <dl className="inspector-facts">
              <div>
                <dt>데이터와 이어진 개체</dt>
                <dd>
                  {
                    analysis.entities.filter((e) =>
                      ['data', 'model', 'term'].includes(linkKind(e.link)),
                    ).length
                  }
                  개 / 전체 {analysis.entities.length}개
                </dd>
              </div>
              <div>
                <dt>새로 제안한 개념·관계</dt>
                <dd>
                  개념 {analysis.class_proposals.length} · 관계 {analysis.relation_proposals.length}
                  <span className="inspector-note">검토해 반영해야 지식에 들어갑니다.</span>
                </dd>
              </div>
              {analysis.rejected.length > 0 && (
                <div>
                  <dt>근거가 원문에 없어 버린 주장</dt>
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
                <dt>분석</dt>
                <dd>
                  <span className="inspector-note">
                    {analysis.model} · 프롬프트 {analysis.prompt_version} · 지식 v
                    {analysis.knowledge_version ?? '—'}의 개념·관계로 읽음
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
                {entities[0].proposed_concept && <em className="tag warning">새 개념 제안</em>}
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
                            언급 {e.mentions.length}
                            {e.aliases.length > 0 && ` · ${e.aliases.join(', ')}`}
                          </small>
                        </span>
                        <span className="document-link" data-kind={kind}>
                          {LINK[kind].label}
                        </span>
                      </button>
                      {open && (
                        <div className="item-body">
                          <dl className="item-facts">
                            <div>
                              <dt>이 개체</dt>
                              <dd>
                                <code>{e.link.iri ? shortIri(e.link.iri) : '없음'}</code>
                              </dd>
                            </div>
                            <div>
                              <dt>찾은 방법</dt>
                              <dd>
                                {LINK[kind].note}
                                {linkReason(e.link) && (
                                  <span className="inspector-note">{linkReason(e.link)}</span>
                                )}
                              </dd>
                            </div>
                            {e.link.candidates.length > 0 && (
                              <div>
                                <dt>같을 수도 있는 개체</dt>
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
                    {r.proposed_predicate && <span className="tag warning">새 관계 제안</span>}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="inspector-note">이 문서에서 읽은 관계가 없습니다.</p>
          ))}

        {tab === 'statements' && (
          <ul className="item-list">
            {analysis.statements.map((s) => (
              <li key={s.id} className="item" data-open={isChosen('statement', s.id)}>
                <button
                  type="button"
                  className="item-head"
                  onClick={() => onChoose({ kind: 'statement', id: s.id })}
                >
                  <span>
                    <strong>
                      <em className="tag" data-kind={s.kind}>
                        {STATEMENT[s.kind]}
                      </em>{' '}
                      {s.term}
                    </strong>
                    <small>{s.text}</small>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}

        {tab === 'proposals' && (
          <>
            <p className="inspector-note">
              이 문서가 지식에 없는 개념·관계를 보았습니다. 반영하면 다른 문서에서도 같은 개념으로
              읽습니다. 각 제안의 근거를 눌러 원문에서 확인하세요.
            </p>
            <button type="button" className="document-discuss" onClick={onDiscuss}>
              <Sparkles size={15} aria-hidden="true" />
              <span>
                <strong>지식 담당과 검토하기</strong>
                <small>
                  이미 있는 지식·다른 문서·대기 변경과 맞춰 보고 묶거나 고쳐서 반영합니다
                </small>
              </span>
            </button>
            <ul className="item-list">
              {analysis.class_proposals.map((p) => (
                <li key={p.name} className="item proposal" data-open={isChosen('proposal', p.name)}>
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onChoose({ kind: 'proposal', id: p.name })}
                  >
                    <span>
                      <small className="proposal-kind">새 개념</small>
                      <strong>
                        {p.label} <code>{p.name}</code>
                      </strong>
                      {p.description && <small>{p.description}</small>}
                    </span>
                  </button>
                </li>
              ))}
              {analysis.relation_proposals.map((p) => (
                <li key={p.name} className="item proposal" data-open={isChosen('proposal', p.name)}>
                  <button
                    type="button"
                    className="item-head"
                    onClick={() => onChoose({ kind: 'proposal', id: p.name })}
                  >
                    <span>
                      <small className="proposal-kind">새 관계</small>
                      <strong className="document-relation">
                        {conceptLabel(p.domain)}
                        <em>
                          {p.label}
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
                  title="이 문서에서 온 대기 변경"
                />
              </DraftProvider>
            )}
          </>
        )}
      </div>
    </div>
  );
}
