import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUp } from 'lucide-react';
import { useEffect, useRef, useState, type CSSProperties } from 'react';
import { useParams } from 'react-router';
import { useProjectActivity } from '../../lib/activity';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { projectsApi } from '../../lib/projects';
import { questionsApi } from '../../lib/questions';
import { sourcesApi } from '../../lib/sources';
import { useKnowledge } from '../source/KnowledgeView';
import { AnswerCard } from './AnswerCard';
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

/** A few questions the active knowledge can answer, from its most asked-about metrics. */
function examples(snapshot: KnowledgeSnapshot | undefined): string[] {
  if (!snapshot) return [];
  const role = new Map(snapshot.tables.map((t) => [t.id, t.role]));
  const valid = snapshot.metrics.filter((m) => m.status === 'valid');
  const events = valid.filter((m) => role.get(m.table) === 'event' && m.time_column);
  const states = valid.filter((m) => role.get(m.table) === 'snapshot');
  return [
    ...events.slice(0, 1).map((m) => `지난달 ${m.label}`),
    ...events.slice(1, 2).map((m) => `최근 7일 일별 ${m.label}`),
    ...states.slice(0, 1).map((m) => m.label),
  ];
}

function Questions({
  projectId,
  name,
  enabled,
}: {
  projectId: string;
  name: string;
  enabled: boolean;
}) {
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const [text, setText] = useState('');
  const end = useRef<HTMLDivElement>(null);
  const questions = useQuery({
    queryKey: ['questions', projectId],
    queryFn: () => questionsApi.list(projectId),
    enabled,
    refetchInterval: (query) =>
      query.state.data?.questions.some((q) => q.status === 'running') ? 2000 : false,
  });
  const ask = useMutation({
    mutationFn: (question: string) => questionsApi.ask(projectId, question),
    onSuccess: () => setText(''),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['questions', projectId] }),
  });
  const thread = [...(questions.data?.questions ?? [])].reverse();
  const last = thread.at(-1);
  useEffect(() => {
    end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [thread.length, last?.status]);
  const ready = enabled && knowledge.isSuccess;
  const send = (question: string) => {
    if (question.trim() && !ask.isPending) ask.mutate(question.trim());
  };

  return (
    <main className="question-main">
      {enabled && questions.isPending ? (
        <div className="question-thread" />
      ) : thread.length === 0 ? (
        <div className="question-welcome">
          <img className="question-mark" src="/brand-mark.svg" alt="" />
          <h1>연결된 지식에서 답을 찾으세요.</h1>
          <p>질문을 입력하면 관련 자료를 찾아 근거와 함께 답합니다.</p>
          {ready && (
            <div className="question-examples">
              {examples(knowledge.data.snapshot).map((example) => (
                <button key={example} type="button" onClick={() => send(example)}>
                  {example}
                </button>
              ))}
            </div>
          )}
        </div>
      ) : (
        <div className="question-thread" aria-live="polite">
          {thread.map((question) => (
            <AnswerCard key={question.id} question={question} />
          ))}
          <div ref={end} />
        </div>
      )}
      <form
        className="question-composer"
        onSubmit={(event) => {
          event.preventDefault();
          send(text);
        }}
      >
        <label className="visually-hidden" htmlFor="question">
          질문
        </label>
        <textarea
          id="question"
          rows={2}
          disabled={!ready}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              send(text);
            }
          }}
          placeholder={
            ready
              ? '예: 7월 국가별 매출 상위 5개'
              : '질문은 데이터베이스 분석이 끝난 뒤 사용할 수 있습니다.'
          }
        />
        {ask.isError && (
          <p className="form-error composer-error" role="alert">
            {ask.error.message}
          </p>
        )}
        <div className="composer-footer">
          <span>
            {name}
            {knowledge.data && ` · 지식 v${knowledge.data.version.version}`}
          </span>
          <button
            type="submit"
            className="send-button"
            aria-label="질문 보내기"
            disabled={!ready || !text.trim() || ask.isPending}
          >
            <ArrowUp size={17} aria-hidden="true" />
          </button>
        </div>
      </form>
    </main>
  );
}

type Modal = { selected?: SourceKind; sourceId?: string; origin: CSSProperties };

export function ProjectPage() {
  const { projectId = '' } = useParams();
  const [modal, setModal] = useState<Modal | null>(null);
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
  const knowledge = useKnowledge(projectId);
  const activity = useProjectActivity(
    projectId,
    (sources.data?.sources ?? []).map((s) => s.id),
  );

  if (project.isPending) return <p className="page-status">불러오는 중</p>;
  if (project.isError) {
    return (
      <p className="page-status" role="alert">
        {project.error.message}
      </p>
    );
  }

  const knownTables = knowledge.isPending
    ? undefined
    : (knowledge.data?.snapshot.tables.length ?? 0);
  const items = summaries(sources.data?.sources.length, knownTables);
  // A saved source opens in the sources window, where its analysis shows progress.
  const openSource = (sourceId: string) =>
    setModal({ selected: 'databases', sourceId, origin: {} });
  return (
    <div className="project-canvas">
      <div className="glass-workspace">
        <SourcesPanel
          items={items}
          snapshot={knowledge.data?.snapshot}
          running={activity.running}
          onOpen={(selected, rect) => setModal({ selected, origin: originOf(rect) })}
        />
        <Questions
          projectId={projectId}
          name={project.data.name}
          enabled={(sources.data?.sources.length ?? 0) > 0}
        />
      </div>

      <SourcesModal
        projectId={projectId}
        open={modal !== null}
        selected={modal?.selected}
        sourceId={modal?.sourceId}
        origin={modal?.origin ?? {}}
        items={items}
        sources={sources.data?.sources}
        canEdit={project.data.role !== 'viewer'}
        onSelect={(selected) => setModal((current) => current && { ...current, selected })}
        onOpenSource={(sourceId) => setModal((current) => current && { ...current, sourceId })}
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
      {activity.finished && (
        <div className="toast" role="status">
          <span className="toast-dot" data-status={activity.finished.status} aria-hidden="true" />
          {activity.finished.status === 'succeeded'
            ? `분석이 끝나 지식 v${activity.finished.knowledge_version ?? ''}이 반영됐습니다.`
            : '분석이 실패했습니다. 소스의 분석 탭에서 이유를 확인하세요.'}
          <button type="button" onClick={activity.dismiss} aria-label="알림 닫기">
            ×
          </button>
        </div>
      )}
      <CsvUploadDialog
        projectId={projectId}
        open={uploading}
        onClose={() => setUploading(false)}
        onSaved={openSource}
      />
      <ConnectDatabaseDialog
        projectId={projectId}
        open={connecting}
        onClose={() => setConnecting(false)}
        onSaved={openSource}
      />
    </div>
  );
}
