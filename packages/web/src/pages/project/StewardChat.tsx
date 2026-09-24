import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUp, Check, Database, GitPullRequestArrow, Sparkles, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { describeChange, knowledgeApi } from '../../lib/knowledge';
import { chatApi, type ChatCheck, type ChatMessage } from '../../lib/knowledgeChat';
import { useKnowledge } from '../source/KnowledgeView';
import './steward.css';

/** What the conversation opens with: the answer it is about, and words to start from. */
export type StewardStart = { questionId?: string; question?: string; seed?: string };

function CheckView({ check }: { check: ChatCheck }) {
  return (
    <details className="steward-check" open={!check.error && check.rows.length <= 6}>
      <summary>
        <Database size={13} aria-hidden="true" />
        데이터로 확인 · {check.label}
        {check.error ? <em data-failed>확인하지 못함</em> : <em>{check.rows.length}행</em>}
      </summary>
      {check.error ? (
        <p className="steward-check-error">{check.error}</p>
      ) : (
        <table>
          <thead>
            <tr>
              {check.columns.map((c) => (
                <th key={c}>{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {check.rows.map((row, i) => (
              <tr key={i}>
                {row.map((v, j) => (
                  <td key={j}>{v ?? '—'}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {check.sql && (
        <details className="steward-sql">
          <summary>SQL</summary>
          <pre>{check.sql}</pre>
        </details>
      )}
    </details>
  );
}

/**
 * A conversation with the knowledge steward, beside the answers: it knows the whole
 * knowledge, checks what is said against the data, and proposes changes that wait for
 * review. Nothing said here changes the knowledge until a proposal is accepted and applied.
 */
export function StewardChat({
  projectId,
  start,
  canEdit,
  onClose,
}: {
  projectId: string;
  start: StewardStart;
  canEdit: boolean;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const [chatId, setChatId] = useState<string | null>(null);
  const [text, setText] = useState(start.seed ?? '');
  const end = useRef<HTMLDivElement>(null);
  const earlier = useQuery({
    queryKey: ['knowledge-chats', projectId],
    queryFn: () => chatApi.list(projectId),
    select: (data) => data.chats,
  });
  const chat = useQuery({
    queryKey: ['knowledge-chat', projectId, chatId],
    queryFn: () => chatApi.get(projectId, chatId!),
    enabled: chatId !== null,
    refetchInterval: (query) => (query.state.data?.status === 'thinking' ? 1500 : false),
  });
  const put = (next: Awaited<ReturnType<typeof chatApi.get>>) => {
    setChatId(next.id);
    queryClient.setQueryData(['knowledge-chat', projectId, next.id], next);
  };
  const send = useMutation({
    mutationFn: (message: string) =>
      chatId
        ? chatApi.send(projectId, chatId, message)
        : chatApi.start(projectId, message, start.questionId),
    onSuccess: (next) => {
      put(next);
      setText('');
      void queryClient.invalidateQueries({ queryKey: ['knowledge-chats', projectId] });
    },
  });
  const accept = useMutation({
    mutationFn: (index: number) => chatApi.accept(projectId, chatId!, index),
    onSuccess: (next) => {
      put(next);
      void queryClient.invalidateQueries({ queryKey: ['knowledge-changes', projectId] });
    },
  });
  const apply = useMutation({
    mutationFn: (changeId: string) => knowledgeApi.applyTogether(projectId, [changeId]),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['knowledge', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['knowledge-changes', projectId] });
    },
  });
  const messages: ChatMessage[] = chat.data?.messages ?? [];
  const thinking = send.isPending || chat.data?.status === 'thinking';
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' });
  }, [messages.length, thinking]);
  const snapshot = knowledge.data?.snapshot;
  const applied = apply.data?.changes[0]?.applied_version;

  return (
    <aside className="steward-panel" aria-label="지식 담당">
      <header className="steward-head">
        <span className="steward-mark" aria-hidden="true">
          <Sparkles size={16} />
        </span>
        <span>
          <strong>지식 담당</strong>
          <small>지식 전체를 보고 데이터로 확인하며, 합의한 것을 변경으로 제안합니다</small>
        </span>
        <button type="button" className="dialog-close" aria-label="닫기" onClick={onClose}>
          <X size={18} aria-hidden="true" />
        </button>
      </header>
      {(earlier.data?.length ?? 0) > 0 && (
        <label className="steward-earlier">
          <span>지난 대화</span>
          <select value={chatId ?? ''} onChange={(event) => setChatId(event.target.value || null)}>
            <option value="">새 대화</option>
            {earlier.data!.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </select>
        </label>
      )}
      {(chat.data?.about?.question ?? (chatId ? null : start.question)) && (
        <p className="steward-about">
          이 답에 대해 · <strong>{chat.data?.about?.question ?? start.question}</strong>
        </p>
      )}
      <div className="steward-thread">
        {messages.length === 0 && !thinking && (
          <p className="steward-empty">
            무엇이 다르게 읽혀야 하는지 말해 주세요. 지금 지식과 맞춰 보고, 데이터로 세어 본 뒤,
            합의한 내용을 지식 변경으로 제안합니다.
          </p>
        )}
        {messages.map((message, index) => (
          <div key={index} className="steward-message" data-role={message.role}>
            {message.checks.map((check, i) => (
              <CheckView key={i} check={check} />
            ))}
            <p>{message.text}</p>
            {message.proposal && (
              <div className="steward-proposal">
                <p className="steward-proposal-head">
                  <GitPullRequestArrow size={14} aria-hidden="true" />
                  제안 · {message.proposal.summary}
                </p>
                <ul>
                  {message.proposal.changes.map((c, i) => (
                    <li key={i}>{snapshot ? describeChange(c, snapshot) : c.kind}</li>
                  ))}
                </ul>
                {message.proposal.change_id ? (
                  <div className="steward-proposal-state">
                    <Check size={14} aria-hidden="true" />
                    {applied && apply.variables === message.proposal.change_id
                      ? `지식 v${applied}로 반영했습니다`
                      : '검토 대기 중 · 지식 창의 검토할 변경에서 반영합니다'}
                    {canEdit && !applied && (
                      <button
                        type="button"
                        className="draft-button accept"
                        disabled={apply.isPending}
                        onClick={() => apply.mutate(message.proposal!.change_id!)}
                      >
                        지금 반영하기{snapshot ? ` (v${snapshot.version + 1})` : ''}
                      </button>
                    )}
                  </div>
                ) : (
                  <button
                    type="button"
                    className="draft-button accept"
                    disabled={accept.isPending}
                    onClick={() => accept.mutate(index)}
                  >
                    대기 변경으로 담기
                  </button>
                )}
              </div>
            )}
          </div>
        ))}
        {thinking && (
          <p className="steward-thinking" role="status">
            <span className="activity-dot" aria-hidden="true" />
            지식을 살펴보고 데이터를 세어 보는 중
          </p>
        )}
        {chat.data?.status === 'failed' && (
          <p className="form-error" role="alert">
            답하지 못했습니다. {chat.data.error}
          </p>
        )}
        {(send.isError || accept.isError || apply.isError) && (
          <p className="form-error" role="alert">
            {(send.error ?? accept.error ?? apply.error)?.message}
          </p>
        )}
        <div ref={end} />
      </div>
      <form
        className="steward-composer"
        onSubmit={(event) => {
          event.preventDefault();
          if (text.trim() && !thinking) send.mutate(text.trim());
        }}
      >
        <textarea
          aria-label="지식 담당에게"
          rows={3}
          value={text}
          placeholder="예: 이탈은 CHURN이면서 표준 유저(col_14='Y')이고 제외 유저가 아니어야 해요"
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              event.currentTarget.form?.requestSubmit();
            }
          }}
        />
        <button type="submit" aria-label="보내기" disabled={thinking || !text.trim()}>
          <ArrowUp size={17} aria-hidden="true" />
        </button>
      </form>
    </aside>
  );
}
