import { ArrowLeft, ArrowRight, Database, FileSpreadsheet, Plus } from 'lucide-react';
import { useState, type CSSProperties } from 'react';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { runProgress } from '../../lib/analyses';
import { sourceSummary, type Source } from '../../lib/sources';
import { useLatestAnalysis } from '../source/AnalysisProgress';
import { DocumentsView } from '../documents/DocumentsView';
import { KnowledgeView } from '../source/KnowledgeView';
import { SourceDetail } from '../source/SourceDetail';
import type { View } from '../source/knowledge-focus';
import { displayValue, type SourceKind, type SourceSummary } from './KnowledgePanel';

const COMING: Partial<Record<SourceKind, string>> = {
  apis: 'API를 등록하면 데이터의 식별자로 최신 값을 조회합니다. 다음 단계에서 제공합니다.',
};

function SourceStatus({ projectId, sourceId }: { projectId: string; sourceId: string }) {
  const run = useLatestAnalysis(projectId, sourceId).data;
  if (!run) return null;
  return (
    <span className="source-status" data-status={run.status}>
      <span className="activity-dot" aria-hidden="true" />
      {run.status === 'running'
        ? `분석 중 · ${runProgress(run)}`
        : run.status === 'succeeded'
          ? `분석 완료 · 지식 v${run.knowledge_version ?? ''}`
          : '분석 실패'}
    </span>
  );
}

function DatabaseView({
  projectId,
  sources,
  canEdit,
  onConnect,
  onUploadCsv,
  onOpen,
}: {
  projectId: string;
  sources: Source[] | undefined;
  canEdit: boolean;
  onConnect: () => void;
  onUploadCsv: () => void;
  onOpen: (sourceId: string) => void;
}) {
  if (!sources) return <p className="page-status">불러오는 중</p>;
  return (
    <>
      {sources.length === 0 ? (
        <p className="sources-empty-copy">
          아직 연결된 데이터가 없습니다. 데이터베이스를 연결하거나 CSV 파일을 올려 시작하세요.
        </p>
      ) : (
        <ul className="database-rows">
          {sources.map((source) => (
            <li key={source.id} className="database-row">
              {source.kind === 'csv_upload' ? (
                <FileSpreadsheet size={20} aria-hidden="true" />
              ) : (
                <Database size={20} aria-hidden="true" />
              )}
              <span>
                <strong>{source.name}</strong>
                <small>{sourceSummary(source)}</small>
                <SourceStatus projectId={projectId} sourceId={source.id} />
              </span>
              <Button variant="secondary" onClick={() => onOpen(source.id)}>
                분석·지식 보기
                <ArrowRight size={15} aria-hidden="true" />
              </Button>
            </li>
          ))}
        </ul>
      )}
      {canEdit && (
        <div className="sources-modal-actions">
          <Button variant="secondary" onClick={onUploadCsv}>
            <FileSpreadsheet size={16} aria-hidden="true" />
            CSV 업로드
          </Button>
          <Button variant={sources.length === 0 ? 'primary' : 'secondary'} onClick={onConnect}>
            <Plus size={16} aria-hidden="true" />
            연결하기
          </Button>
        </div>
      )}
    </>
  );
}

/** What the window shows: the sources (a kind of them), or the knowledge graph. */
export type ModalView = SourceKind | 'knowledge';

export function SourcesModal({
  projectId,
  open,
  selected,
  knowledgeAt,
  sourceId,
  origin,
  items,
  sources,
  canEdit,
  onSelect,
  onOpenSource,
  onClose,
  onConnect,
  onUploadCsv,
}: {
  projectId: string;
  open: boolean;
  selected: ModalView | undefined;
  /** Where the knowledge graph opens (a concept, a list). */
  knowledgeAt?: View;
  /** A source opened from the database list. */
  sourceId: string | undefined;
  origin: CSSProperties;
  items: SourceSummary[];
  sources: Source[] | undefined;
  canEdit: boolean;
  onSelect: (kind: ModalView | undefined) => void;
  onOpenSource: (sourceId: string | undefined) => void;
  onClose: () => void;
  onConnect: () => void;
  onUploadCsv: () => void;
}) {
  const chosen = items.find((item) => item.kind === selected);
  // A document opened from the knowledge graph opens in the documents view.
  const [document, setDocument] = useState<string | null>(null);
  const source = sources?.find((s) => s.id === sourceId);
  const knowledge = selected === 'knowledge';
  // Documents open narrow; a document opens beside the list, the two side by side.
  const [reading, setReading] = useState(false);
  const documents = !sourceId && chosen?.kind === 'documents';
  const wide = Boolean(sourceId) || knowledge;
  return (
    <Dialog
      open={open}
      title={source?.name ?? (knowledge ? '지식 그래프' : (chosen?.title ?? '소스'))}
      onClose={onClose}
      className={`sources-modal${wide ? ' sources-modal-wide' : ''}${
        documents ? ` sources-modal-documents${reading ? ' sources-modal-stage' : ''}` : ''
      }`}
      style={origin}
    >
      {sourceId ? (
        <div className="sources-modal-view" key={`source-${sourceId}`}>
          <button
            type="button"
            className="sources-modal-back"
            onClick={() => onOpenSource(undefined)}
          >
            <ArrowLeft size={15} aria-hidden="true" />
            데이터베이스 목록
          </button>
          <SourceDetail projectId={projectId} sourceId={sourceId} canEdit={canEdit} />
        </div>
      ) : knowledge ? (
        <div className="sources-modal-view" key="knowledge">
          <p className="sources-modal-intro">업무 개념과 그 관계, 지표와 배운 용어</p>
          <KnowledgeView
            projectId={projectId}
            mode="graph"
            canEdit={canEdit}
            initial={knowledgeAt}
            onOpenDocument={(id) => {
              setDocument(id);
              onSelect('documents');
            }}
          />
        </div>
      ) : chosen ? (
        <div className="sources-modal-view" key={chosen.kind}>
          <button type="button" className="sources-modal-back" onClick={() => onSelect(undefined)}>
            <ArrowLeft size={15} aria-hidden="true" />
            소스 목록
          </button>
          <p className="sources-modal-intro">{chosen.caption}</p>
          {chosen.kind === 'databases' ? (
            <DatabaseView
              projectId={projectId}
              sources={sources}
              canEdit={canEdit}
              onConnect={onConnect}
              onUploadCsv={onUploadCsv}
              onOpen={onOpenSource}
            />
          ) : chosen.kind === 'documents' ? (
            <DocumentsView
              projectId={projectId}
              canEdit={canEdit}
              initial={document}
              onOpenedChange={setReading}
            />
          ) : (
            <p className="sources-empty-copy">{COMING[chosen.kind]}</p>
          )}
        </div>
      ) : (
        <div className="sources-modal-view" key="directory">
          <p className="sources-modal-intro">소스를 선택해 자세히 살펴보세요.</p>
          <div className="sources-directory">
            {items.map((item) => (
              <button
                key={item.kind}
                type="button"
                className={`sources-category sources-category-${item.kind}`}
                aria-label={`${item.title} 보기`}
                onClick={() => onSelect(item.kind)}
              >
                <span className="sources-symbol" aria-hidden="true">
                  <item.icon size={20} />
                </span>
                <span className="sources-category-text">
                  <strong>{item.title}</strong>
                  <span className="sources-category-caption">
                    {item.caption} ·{' '}
                    {item.value === null
                      ? '준비 중'
                      : item.kind === 'databases' && item.value === 0
                        ? '데이터베이스를 연결해 시작하세요'
                        : '요약 보기'}
                  </span>
                </span>
                <span className="sources-category-value">{displayValue(item.value)}</span>
                <ArrowRight size={17} aria-hidden="true" />
              </button>
            ))}
          </div>
        </div>
      )}
    </Dialog>
  );
}
