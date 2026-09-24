import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUp, DatabaseZap, Upload } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useParams, useSearchParams } from 'react-router';
import { HeaderCenterPortal, HeaderPortal } from '../../app/HeaderSlot';
import { Sheet } from '../../components/glass/Sheet';
import { useProjectActivity } from '../../lib/activity';
import { knowledgeApi, type KnowledgeSnapshot } from '../../lib/knowledge';
import { runProgress } from '../../lib/analyses';
import { projectsApi } from '../../lib/projects';
import { questionsApi } from '../../lib/questions';
import { sourcesApi } from '../../lib/sources';
import { currentDocuments, DocumentsView, useDocuments } from '../documents/DocumentsView';
import { KnowledgeView, useKnowledge } from '../source/KnowledgeView';
import { SourceDetail } from '../source/SourceDetail';
import { AnswerCard } from './AnswerCard';
import { StewardChat, type StewardStart } from './StewardChat';
import { ConnectDatabaseDialog } from './ConnectDatabaseDialog';
import { ConversationMenu } from './ConversationMenu';
import { CsvUploadDialog } from './CsvUploadDialog';
import { Overview, type Open } from './overview/Overview';
import './project.css';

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
  canEdit,
  onOpenKnowledge,
  conversation = null,
  asking,
}: {
  projectId: string;
  name: string;
  enabled: boolean;
  canEdit: boolean;
  onOpenKnowledge: () => void;
  /** A conversation to open, or null for a new one. */
  conversation?: string | null;
  /** A question to ask on arrival (from the overview's question bar). */
  asking?: string;
}) {
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const [text, setText] = useState('');
  const [current, setCurrent] = useState<string | null>(conversation);
  const [steward, setSteward] = useState<StewardStart | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const conversations = useQuery({
    queryKey: ['conversations', projectId],
    queryFn: () => questionsApi.conversations(projectId),
    enabled,
  });
  const questions = useQuery({
    queryKey: ['conversation', projectId, current],
    queryFn: () => questionsApi.inConversation(projectId, current!),
    enabled: enabled && current !== null,
    refetchInterval: (query) =>
      query.state.data?.questions.some(
        (q) => q.status === 'running' || q.ontop?.status === 'running',
      )
        ? 2000
        : false,
  });
  const compare = useMutation({
    mutationFn: (id: string) => questionsApi.compare(projectId, id),
    onSuccess: (question) => refresh(question.conversation_id),
  });
  const refresh = (conversationId: string) => {
    void queryClient.invalidateQueries({ queryKey: ['conversation', projectId, conversationId] });
    void queryClient.invalidateQueries({ queryKey: ['conversations', projectId] });
  };
  const ask = useMutation({
    mutationFn: (question: string) => questionsApi.ask(projectId, question, current ?? undefined),
    onSuccess: (asked) => {
      setText('');
      setCurrent(asked.conversation_id);
      refresh(asked.conversation_id);
    },
  });
  const reply = useMutation({
    mutationFn: ({ id, answer }: { id: string; answer: { option?: number; text?: string } }) =>
      questionsApi.reply(projectId, id, answer),
    onSuccess: (asked) => {
      refresh(asked.conversation_id);
      void queryClient.invalidateQueries({ queryKey: ['knowledge', projectId] });
    },
  });
  const remember = useMutation({
    mutationFn: ({ id, index }: { id: string; index: number }) =>
      questionsApi.remember(projectId, id, index),
    onSuccess: (question) => {
      refresh(question.conversation_id);
      void queryClient.invalidateQueries({ queryKey: ['knowledge', projectId] });
    },
  });
  const thread = current ? (questions.data?.questions ?? []) : [];
  const last = thread.at(-1);
  // A reply's new knowledge version arrives when the repeated question finishes.
  const learned = thread.filter((q) => q.knowledge_added).length;
  useEffect(() => {
    if (learned) void queryClient.invalidateQueries({ queryKey: ['knowledge', projectId] });
  }, [learned, projectId, queryClient]);
  useEffect(() => {
    end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [thread.length, last?.status]);
  const ready = enabled && knowledge.isSuccess;
  const send = (question: string) => {
    if (question.trim() && !ask.isPending) ask.mutate(question.trim());
  };
  const asked = useRef(false);
  useEffect(() => {
    if (asking && ready && !asked.current) {
      asked.current = true;
      ask.mutate(asking);
    }
  }, [asking, ready, ask]);

  return (
    <>
      <main className="question-main">
        {current && questions.isPending ? (
          <div className="question-thread" />
        ) : thread.length === 0 ? (
          <div className="question-welcome">
            <img className="question-mark" src="/brand-mark.svg" alt="" />
            <h1>연결된 지식에서 답을 찾으세요.</h1>
            <p>모르는 말은 되물어 배우고, 배운 것은 지식으로 쌓입니다.</p>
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
              <AnswerCard
                key={question.id}
                question={question}
                canReply={canEdit}
                replying={reply.isPending}
                onReply={(answer) => reply.mutate({ id: question.id, answer })}
                onRemember={(index) => remember.mutate({ id: question.id, index })}
                onCompare={() => compare.mutate(question.id)}
                onOpenKnowledge={onOpenKnowledge}
                onDiscuss={(seed) =>
                  setSteward({ questionId: question.id, question: question.question, seed })
                }
              />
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
              !ready
                ? '질문은 데이터베이스 분석이 끝난 뒤 사용할 수 있습니다.'
                : current
                  ? '이어서 질문하기 (예: 그럼 국가별로는?)'
                  : '예: 7월 국가별 매출 상위 5개'
            }
          />
          {(ask.isError || reply.isError) && (
            <p className="form-error composer-error" role="alert">
              {(ask.error ?? reply.error)?.message}
            </p>
          )}
          <div className="composer-footer">
            <span>
              {name}
              {knowledge.data && ` · 지식 v${knowledge.data.version.version}`}
              {(knowledge.data?.snapshot.terms?.length ?? 0) > 0 &&
                ` · 배운 용어 ${knowledge.data?.snapshot.terms?.length}`}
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
      <ConversationMenu
        conversations={conversations.data?.conversations ?? []}
        current={current}
        onPick={setCurrent}
        onNew={() => {
          setCurrent(null);
          setText('');
        }}
      />
      {steward && (
        <StewardChat
          key={`${steward.questionId}:${steward.seed}`}
          projectId={projectId}
          start={steward}
          canEdit={canEdit}
          onClose={() => setSteward(null)}
        />
      )}
    </>
  );
}

const VIEWS: { view: Open['view'] | 'overview'; label: string }[] = [
  { view: 'overview', label: '개요' },
  { view: 'knowledge', label: '지식' },
  { view: 'documents', label: '문서' },
  { view: 'conversation', label: '대화' },
];

/** What is open over the overview, kept in the address so back and forward work. */
function useOpen(): [Open | null, (open: Open | null) => void] {
  const [params, setParams] = useSearchParams();
  const view = params.get('view');
  const id = params.get('id') ?? undefined;
  const open: Open | null =
    view === 'source' && id
      ? { view, id }
      : view === 'documents'
        ? { view, id }
        : view === 'knowledge'
          ? {
              view,
              concept: params.get('concept') ?? undefined,
              list: (params.get('list') as 'proposals' | 'reviews' | null) ?? undefined,
            }
          : view === 'conversation'
            ? { view, id, ask: params.get('ask') ?? undefined }
            : null;
  const set = (next: Open | null) => {
    if (!next) return setParams({});
    const entries = Object.entries(next).filter(([, v]) => v !== undefined) as [string, string][];
    setParams(Object.fromEntries(entries));
  };
  return [open, set];
}

export function ProjectPage() {
  const { projectId = '' } = useParams();
  const [open, setOpen] = useOpen();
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
  const documents = useDocuments(projectId);
  const changes = useQuery({
    queryKey: ['knowledge-changes', projectId],
    queryFn: () => knowledgeApi.changes(projectId),
    enabled: project.isSuccess,
  });
  const versions = useQuery({
    queryKey: ['knowledge-versions', projectId],
    queryFn: () => knowledgeApi.versions(projectId),
    enabled: project.isSuccess,
  });
  const conversations = useQuery({
    queryKey: ['conversations', projectId],
    queryFn: () => questionsApi.conversations(projectId),
    enabled: project.isSuccess,
  });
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
  const canEdit = project.data.role !== 'viewer';
  const current = documents.data ? currentDocuments(documents.data) : [];
  // What each running analysis is doing, by source: shown on its card.
  const running = new Map(activity.running.map((r) => [r.source_id, runProgress(r)]));
  const sourceName = (id: string) =>
    sources.data?.sources.find((s) => s.id === id)?.name ?? '데이터베이스';
  const openSource = (sourceId: string) => setOpen({ view: 'source', id: sourceId });

  return (
    <div className="project-canvas">
      <HeaderCenterPortal>
        <nav className="view-tabs" aria-label="보기">
          {VIEWS.map((v) => (
            <button
              key={v.view}
              type="button"
              aria-current={(open?.view ?? 'overview') === v.view ? 'page' : undefined}
              onClick={() => setOpen(v.view === 'overview' ? null : ({ view: v.view } as Open))}
            >
              {v.label}
            </button>
          ))}
        </nav>
      </HeaderCenterPortal>
      <HeaderPortal>
        <button
          type="button"
          className="glass-icon"
          aria-label="데이터베이스 연결"
          title="데이터베이스 연결"
          disabled={!canEdit}
          onClick={() => setConnecting(true)}
        >
          <DatabaseZap size={17} aria-hidden="true" />
        </button>
        <button
          type="button"
          className="glass-icon"
          aria-label="CSV 올리기"
          title="CSV 올리기"
          disabled={!canEdit}
          onClick={() => setUploading(true)}
        >
          <Upload size={17} aria-hidden="true" />
        </button>
      </HeaderPortal>

      <Overview
        name={project.data.name}
        snapshot={knowledge.data?.snapshot}
        version={knowledge.data?.version.version}
        sources={sources.data?.sources ?? []}
        running={running}
        documents={current}
        changes={changes.data?.changes ?? []}
        versions={versions.data?.versions ?? []}
        conversations={conversations.data?.conversations ?? []}
        canAsk={(sources.data?.sources.length ?? 0) > 0 && knowledge.isSuccess}
        canEdit={canEdit}
        onOpen={setOpen}
        onConnect={() => setConnecting(true)}
        onUploadCsv={() => setUploading(true)}
      />

      {open?.view === 'source' && (
        <Sheet crumbs={[{ label: sourceName(open.id) }]} onClose={() => setOpen(null)}>
          <SourceDetail projectId={projectId} sourceId={open.id} canEdit={canEdit} />
        </Sheet>
      )}
      {open?.view === 'documents' && (
        <Sheet crumbs={[{ label: '문서' }]} onClose={() => setOpen(null)}>
          <DocumentsView projectId={projectId} canEdit={canEdit} initial={open.id ?? null} />
        </Sheet>
      )}
      {open?.view === 'knowledge' && (
        <Sheet
          crumbs={[
            { label: '지식 그래프', onOpen: () => setOpen({ view: 'knowledge' }) },
            ...(open.concept
              ? [
                  {
                    label:
                      knowledge.data?.snapshot.concepts?.find((c) => c.name === open.concept)
                        ?.label ?? open.concept,
                  },
                ]
              : open.list
                ? [{ label: '검토' }]
                : []),
          ]}
          onClose={() => setOpen(null)}
        >
          <KnowledgeView
            key={`${open.concept ?? ''}:${open.list ?? ''}`}
            projectId={projectId}
            mode="graph"
            canEdit={canEdit}
            onOpenDocument={(id) => setOpen({ view: 'documents', id })}
            initial={
              open.concept
                ? {
                    focus: { kind: 'concept', id: open.concept },
                    drill: null,
                  }
                : open.list
                  ? { focus: { kind: 'list', list: open.list }, drill: null }
                  : undefined
            }
          />
        </Sheet>
      )}
      {open?.view === 'conversation' && (
        <Sheet crumbs={[{ label: '대화' }]} onClose={() => setOpen(null)}>
          <div className="conversation-sheet">
            <Questions
              key={open.id ?? open.ask ?? 'new'}
              projectId={projectId}
              name={project.data.name}
              enabled={(sources.data?.sources.length ?? 0) > 0}
              canEdit={canEdit}
              conversation={open.id ?? null}
              asking={open.ask}
              onOpenKnowledge={() => setOpen({ view: 'knowledge' })}
            />
          </div>
        </Sheet>
      )}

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
