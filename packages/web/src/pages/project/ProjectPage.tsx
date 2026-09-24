import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUp } from 'lucide-react';
import { useEffect, useRef, useState, type CSSProperties } from 'react';
import { useParams } from 'react-router';
import { useProjectActivity } from '../../lib/activity';
import { knowledgeApi, type KnowledgeSnapshot } from '../../lib/knowledge';
import { projectsApi } from '../../lib/projects';
import { questionsApi } from '../../lib/questions';
import { sourcesApi } from '../../lib/sources';
import { currentDocuments, useDocuments } from '../documents/DocumentsView';
import type { View } from '../source/knowledge-focus';
import { useKnowledge } from '../source/KnowledgeView';
import { AnswerCard } from './AnswerCard';
import { StewardChat, type StewardStart } from './StewardChat';
import { ConnectDatabaseDialog } from './ConnectDatabaseDialog';
import { ConversationMenu } from './ConversationMenu';
import { CsvUploadDialog } from './CsvUploadDialog';
import { KnowledgePanel, summaries } from './KnowledgePanel';
import { SourcesModal, type ModalView } from './SourcesModal';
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
  canEdit,
  onOpenKnowledge,
}: {
  projectId: string;
  name: string;
  enabled: boolean;
  canEdit: boolean;
  onOpenKnowledge: () => void;
}) {
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const [text, setText] = useState('');
  const [current, setCurrent] = useState<string | null>(null);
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
                  setSteward({
                    about: { kind: 'question', id: question.id, title: question.question },
                    seed,
                  })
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
          key={`${steward.about?.id}:${steward.seed}`}
          projectId={projectId}
          start={steward}
          canEdit={canEdit}
          onClose={() => setSteward(null)}
        />
      )}
    </>
  );
}

type Modal = {
  selected?: ModalView;
  sourceId?: string;
  knowledgeAt?: View;
  origin: CSSProperties;
};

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

  const items = summaries(
    sources.data?.sources.length,
    documents.data ? currentDocuments(documents.data).length : undefined,
  );
  const openKnowledge = (knowledgeAt?: View) =>
    setModal({ selected: 'knowledge', knowledgeAt, origin: {} });
  // A saved source opens in the sources window, where its analysis shows progress.
  const openSource = (sourceId: string) =>
    setModal({ selected: 'databases', sourceId, origin: {} });
  return (
    <div className="project-canvas">
      <div className="glass-workspace">
        <KnowledgePanel
          snapshot={knowledge.data?.snapshot}
          changes={changes.data?.changes ?? []}
          versions={versions.data?.versions ?? []}
          sources={items}
          running={activity.running}
          onOpenKnowledge={openKnowledge}
          onOpenSources={(selected, rect) => setModal({ selected, origin: originOf(rect) })}
        />
        <Questions
          projectId={projectId}
          name={project.data.name}
          enabled={(sources.data?.sources.length ?? 0) > 0}
          canEdit={project.data.role !== 'viewer'}
          onOpenKnowledge={() => openKnowledge()}
        />
      </div>

      <SourcesModal
        projectId={projectId}
        open={modal !== null}
        selected={modal?.selected}
        knowledgeAt={modal?.knowledgeAt}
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
        onChooseCsv={() => setUploading(true)}
      />
    </div>
  );
}
