import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUp, Check, Database, GitPullRequestArrow, Sparkles, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { describeChange, type ChangeSet, type KnowledgeSnapshot } from '../../lib/knowledge';
import {
  chatApi,
  talk,
  type ChatAbout,
  type ChatCheck,
  type ChatMessage,
  type ChatProposal,
  type KnowledgeChat,
} from '../../lib/knowledgeChat';
import { usePendingChanges } from '../source/KnowledgeEditor';
import { useKnowledge } from '../source/KnowledgeView';
import './steward.css';

/** What the conversation opens with: what it is about, and words to start from. */
export type StewardStart = { about?: ChatAbout; seed?: string };

/** What each tool is, for the person watching the steward work. */
const TOOL: Record<string, string> = {
  look_up: '지식 살펴보기',
  find_documents: '문서 찾기',
  pending_changes: '대기 변경 보기',
  measure: '데이터로 세기',
  propose: '제안 정리',
};

const ABOUT: Record<ChatAbout['kind'], string> = { question: '이 답에 대해', document: '문서' };

/** A turn as it happens, before it is recorded. */
type Live = { text: string; tools: string[]; checks: ChatCheck[] };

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

function Waiting({ ids, pending, label }: { ids: string[]; pending: ChangeSet[]; label: string }) {
  if (!ids.length) return null;
  return (
    <div className="steward-waiting">
      <small>{label}</small>
      <ul>
        {ids.map((id) => {
          const change = pending.find((c) => c.id === id);
          return <li key={id}>{change ? change.title : '이미 처리된 변경'}</li>;
        })}
      </ul>
    </div>
  );
}

function ProposalView({
  proposal,
  snapshot,
  pending,
  canEdit,
  busy,
  onApply,
  onReview,
}: {
  proposal: ChatProposal;
  snapshot: KnowledgeSnapshot | undefined;
  pending: ChangeSet[];
  canEdit: boolean;
  busy: boolean;
  onApply: () => void;
  onReview: () => void;
}) {
  return (
    <div className="steward-proposal">
      <p className="steward-proposal-head">
        <GitPullRequestArrow size={14} aria-hidden="true" />
        제안 · {proposal.summary}
      </p>
      {proposal.changes.length > 0 && (
        <ul>
          {proposal.changes.map((c, i) => (
            <li key={i}>{snapshot ? describeChange(c, snapshot) : c.kind}</li>
          ))}
        </ul>
      )}
      <Waiting ids={proposal.applies} pending={pending} label="함께 반영할 대기 변경" />
      <Waiting ids={proposal.replaces} pending={pending} label="대신하고 거둘 대기 변경" />
      {proposal.decided ? (
        <div className="steward-proposal-state">
          <Check size={14} aria-hidden="true" />
          {proposal.decided === 'applied'
            ? proposal.applied_version
              ? `지식 v${proposal.applied_version}로 반영했습니다`
              : '대기 변경을 거뒀습니다'
            : '검토로 보냈습니다 · 지식 창의 검토할 변경에서 반영합니다'}
        </div>
      ) : (
        <div className="steward-proposal-actions">
          {canEdit && (
            <button type="button" className="draft-button accept" disabled={busy} onClick={onApply}>
              반영하기{snapshot ? ` (v${snapshot.version + 1})` : ''}
            </button>
          )}
          <button type="button" className="draft-button" disabled={busy} onClick={onReview}>
            검토로 보내기
          </button>
        </div>
      )}
    </div>
  );
}

/**
 * A conversation with the knowledge steward, anywhere knowledge is looked at: it sees the
 * whole knowledge, what documents said and what waits for review, checks what is said
 * against the data, and proposes what to add, combine, fix or remove. Nothing changes
 * until the person applies a proposal (an editor) or sends it for review.
 */
export function StewardChat({
  projectId,
  start,
  canEdit,
  onClose,
  embedded = false,
}: {
  projectId: string;
  start: StewardStart;
  canEdit: boolean;
  onClose: () => void;
  /** Inside another panel, filling it, instead of floating beside the page. */
  embedded?: boolean;
}) {
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const pending = usePendingChanges(projectId);
  const [chatId, setChatId] = useState<string | null>(null);
  const [text, setText] = useState(start.seed ?? '');
  const [live, setLive] = useState<Live | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const earlier = useQuery({
    queryKey: ['knowledge-chats', projectId],
    queryFn: () => chatApi.list(projectId),
    select: (data) =>
      start.about
        ? data.chats.filter(
            (c) => c.about?.kind === start.about!.kind && c.about.id === start.about!.id,
          )
        : data.chats,
  });
  const chat = useQuery({
    queryKey: ['knowledge-chat', projectId, chatId],
    queryFn: () => chatApi.get(projectId, chatId!),
    enabled: chatId !== null && live === null,
    // A turn still running elsewhere (another tab) is recorded when it ends.
    refetchInterval: (query) => (query.state.data?.status === 'thinking' ? 2000 : false),
  });
  const put = (next: KnowledgeChat) => {
    setChatId(next.id);
    queryClient.setQueryData(['knowledge-chat', projectId, next.id], next);
  };
  const settled = () => {
    void queryClient.invalidateQueries({ queryKey: ['knowledge-chats', projectId] });
    void queryClient.invalidateQueries({ queryKey: ['knowledge-changes', projectId] });
  };
  const send = useMutation({
    mutationFn: async (message: string) => {
      setLive({ text: '', tools: [], checks: [] });
      await talk({ projectId, message, chatId, about: chatId ? null : start.about }, (event) => {
        if (event.type === 'chat' || event.type === 'done') {
          put(event.chat);
          if (event.type === 'chat') setText('');
        } else if (event.type === 'text') {
          setLive((l) => l && { ...l, text: l.text + event.text });
        } else if (event.type === 'tool') {
          setLive((l) => l && { ...l, tools: [...l.tools, event.name] });
        } else if (event.type === 'check') {
          setLive((l) => l && { ...l, checks: [...l.checks, event.check] });
        }
      });
    },
    onSettled: () => {
      setLive(null);
      settled();
    },
  });
  const decide = useMutation({
    mutationFn: ({ index, apply }: { index: number; apply: boolean }) =>
      (apply ? chatApi.apply : chatApi.accept)(projectId, chatId!, index),
    onSuccess: (next, { apply }) => {
      put(next);
      settled();
      if (apply) void queryClient.invalidateQueries({ queryKey: ['knowledge', projectId] });
    },
  });
  const messages: ChatMessage[] = chat.data?.messages ?? [];
  const thinking = live !== null || chat.data?.status === 'thinking';
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end', behavior: 'smooth' });
  }, [messages.length, live?.text, live?.tools.length]);
  const snapshot = knowledge.data?.snapshot;
  const about = chat.data?.about ?? (chatId ? null : start.about);

  return (
    <aside className={`steward-panel${embedded ? ' embedded' : ''}`} aria-label="지식 담당">
      <header className="steward-head">
        <span className="steward-mark" aria-hidden="true">
          <Sparkles size={16} />
        </span>
        <span>
          <strong>지식 담당</strong>
          <small>
            지식·문서·대기 변경을 함께 보고, 데이터로 확인해 무엇을 더하고 묶고 고칠지 제안합니다
          </small>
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
      {about && (
        <p className="steward-about">
          {ABOUT[about.kind]} · <strong>{about.title}</strong>
        </p>
      )}
      <div className="steward-thread">
        {messages.length === 0 && !thinking && (
          <p className="steward-empty">
            무엇을 더하거나 고치고 싶은지 말해 주세요. 지금 지식, 다른 문서가 말한 것, 검토를
            기다리는 변경과 맞춰 보고, 데이터로 세어 본 뒤, 묶거나 고칠 것을 제안합니다. 반영은
            확인을 받은 뒤에 합니다.
          </p>
        )}
        {messages.map((message, index) => (
          <div key={index} className="steward-message" data-role={message.role}>
            {message.checks.map((check, i) => (
              <CheckView key={i} check={check} />
            ))}
            <p>{message.text}</p>
            {message.proposal && (
              <ProposalView
                proposal={message.proposal}
                snapshot={snapshot}
                pending={pending.data ?? []}
                canEdit={canEdit}
                busy={decide.isPending}
                onApply={() => decide.mutate({ index, apply: true })}
                onReview={() => decide.mutate({ index, apply: false })}
              />
            )}
          </div>
        ))}
        {live && (
          <div className="steward-message" data-role="assistant" aria-live="polite">
            {live.tools.length > 0 && (
              <p className="steward-tools">
                {live.tools.map((name, i) => (
                  <span key={i}>{TOOL[name] ?? name}</span>
                ))}
              </p>
            )}
            {live.checks.map((check, i) => (
              <CheckView key={i} check={check} />
            ))}
            {live.text && <p>{live.text}</p>}
          </div>
        )}
        {thinking && !live?.text && (
          <p className="steward-thinking" role="status">
            <span className="activity-dot" aria-hidden="true" />
            지식과 문서, 대기 변경을 살펴보는 중
          </p>
        )}
        {chat.data?.status === 'failed' && (
          <p className="form-error" role="alert">
            답하지 못했습니다. {chat.data.error}
          </p>
        )}
        {(send.isError || decide.isError) && (
          <p className="form-error" role="alert">
            {(send.error ?? decide.error)?.message}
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
          placeholder="예: 이 문서가 말하는 팀 개념, 이미 있는 것과 겹치면 묶어 줘"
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
