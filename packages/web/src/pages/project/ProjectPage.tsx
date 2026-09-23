import { useQuery } from '@tanstack/react-query';
import { ArrowUp } from 'lucide-react';
import { useState, type CSSProperties } from 'react';
import { useParams } from 'react-router';
import { projectsApi } from '../../lib/projects';
import { sourcesApi } from '../../lib/sources';
import { ConnectDatabaseDialog } from './ConnectDatabaseDialog';
import { CsvUploadDialog } from './CsvUploadDialog';
import { SourcesModal } from './SourcesModal';
import { SourcesPanel, summaries, type SourceKind } from './SourcesPanel';
import './project.css';

/** The modal grows out of whatever was clicked. */
function originOf(rect: DOMRect): CSSProperties {
  return {
    '--source-entry-x': `${rect.x + rect.width / 2 - window.innerWidth / 2}px`,
    '--source-entry-y': `${rect.y + rect.height / 2 - window.innerHeight / 2}px`,
  } as CSSProperties;
}

export function ProjectPage() {
  const { projectId = '' } = useParams();
  const [modal, setModal] = useState<{ selected?: SourceKind; origin: CSSProperties } | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [uploading, setUploading] = useState(false);
  const project = useQuery({
    queryKey: ['projects', projectId],
    queryFn: () => projectsApi.get(projectId),
  });
  const sources = useQuery({
    queryKey: ['sources', projectId],
    queryFn: () => sourcesApi.list(projectId),
    enabled: project.isSuccess,
  });

  if (project.isPending) return <p className="page-status">불러오는 중</p>;
  if (project.isError) {
    return (
      <p className="page-status" role="alert">
        {project.error.message}
      </p>
    );
  }

  const items = summaries(sources.data?.sources.length);
  return (
    <div className="project-canvas">
      <div className="glass-workspace">
        <SourcesPanel
          items={items}
          onOpen={(selected, rect) => setModal({ selected, origin: originOf(rect) })}
        />
        <main className="question-main">
          <div className="question-welcome">
            <img className="question-mark" src="/brand-mark.svg" alt="" />
            <h1>연결된 지식에서 답을 찾으세요.</h1>
            <p>질문을 입력하면 관련 자료를 찾아 근거와 함께 답합니다.</p>
          </div>
          <form className="question-composer" onSubmit={(event) => event.preventDefault()}>
            <label className="visually-hidden" htmlFor="question">
              질문
            </label>
            <textarea
              id="question"
              rows={2}
              disabled
              placeholder="질문은 데이터베이스 분석이 끝난 뒤 사용할 수 있습니다."
            />
            <div className="composer-footer">
              <span>{project.data.name}</span>
              <button type="submit" className="send-button" aria-label="질문 보내기" disabled>
                <ArrowUp size={17} aria-hidden="true" />
              </button>
            </div>
          </form>
        </main>
      </div>

      <SourcesModal
        projectId={projectId}
        open={modal !== null}
        selected={modal?.selected}
        origin={modal?.origin ?? {}}
        items={items}
        sources={sources.data?.sources}
        canEdit={project.data.role !== 'viewer'}
        onSelect={(selected) => setModal((current) => current && { ...current, selected })}
        onClose={() => setModal(null)}
        onConnect={() => {
          setModal(null);
          setConnecting(true);
        }}
        onUploadCsv={() => {
          setModal(null);
          setUploading(true);
        }}
      />
      <CsvUploadDialog projectId={projectId} open={uploading} onClose={() => setUploading(false)} />
      <ConnectDatabaseDialog
        projectId={projectId}
        open={connecting}
        onClose={() => setConnecting(false)}
      />
    </div>
  );
}
