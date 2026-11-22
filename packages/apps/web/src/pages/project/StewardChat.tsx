import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowUp, Check, Database, GitPullRequestArrow, Minus, Sparkles, X } from 'lucide-react';
import { useEffect, useRef, useState, type PointerEvent, memo } from 'react';
import { useTranslation } from 'react-i18next';
import { changeSetTitle } from '../../lib/server-messages';
import {
  describeChange,
  reviewReading,
  type ChangeSet,
  type Impact,
  type KnowledgeSnapshot,
} from '../../lib/knowledge';
import {
  chatApi,
  talk,
  type ChatAbout,
  type ChatCheck,
  type ChatMessage,
  type ChatProposal,
  type ChatQuestion,
  type KnowledgeChat,
} from '../../lib/knowledgeChat';
import { LoadError } from '../../components/LoadError';
import { ModelMarkdown } from '../../components/ModelMarkdown';
import { ToEndButton, useStickToBottom } from '../../components/StickToBottom';
import { ImpactView } from '../source/ImpactView';
import { usePendingChanges } from '../source/usePendingReview';
import { useKnowledge } from '../source/KnowledgeView';
import './steward.css';
import { keys } from '../../lib/query-keys';
import { EvaluationButton } from '../evaluation/EvaluationDialog';
import { useRealtimeQuery } from '../../lib/useRealtime';
import { liveInterval } from '../../lib/realtime';
import { jobError } from '../../lib/jobs';

/** What the conversation opens with: what it is about, and words to start from. */
export type StewardStart = { about?: ChatAbout; seed?: string };

/** The steward's tools, named for the person watching it work (steward.tools.*). */
const TOOLS = [
  'look_up',
  'find_documents',
  'pending_changes',
  'measure',
  'propose',
  'ask',
] as const;
const isTool = (name: string): name is (typeof TOOLS)[number] =>
  (TOOLS as readonly string[]).includes(name);

/** A turn as it happens, before it is recorded. */
type Live = {
  /** What the person said, shown at once, before the steward records it. */
  said: string;
  /** The steward has the message: the conversation it is in has come back. */
  heard: boolean;
  text: string;
  tools: string[];
  checks: ChatCheck[];
};

function CheckView({ check }: { check: ChatCheck }) {
  const { t } = useTranslation('project');
  return (
    <details className="steward-check" open={!check.error && check.rows.length <= 6}>
      <summary>
        <Database size={13} aria-hidden="true" />
        {t('steward.check', { label: check.label })}
        {check.error ? (
          <em data-failed>{t('steward.checkFailed')}</em>
        ) : (
          <em>{t('steward.rows', { count: check.rows.length })}</em>
        )}
      </summary>
      {check.error ? (
        <p className="steward-check-error">{jobError(check.error)}</p>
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
  const { t } = useTranslation('project');
  if (!ids.length) return null;
  return (
    <div className="steward-waiting">
      <small>{label}</small>
      <ul>
        {ids.map((id) => {
          const change = pending.find((c) => c.id === id);
          return (
            <li key={id}>{change ? changeSetTitle(change.title) : t('steward.settledChange')}</li>
          );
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
  projectId,
  onApply,
  onReview,
}: {
  projectId: string;
  proposal: ChatProposal;
  snapshot: KnowledgeSnapshot | undefined;
  pending: ChangeSet[];
  canEdit: boolean;
  busy: boolean;
  onApply: (read: Impact) => void;
  onReview: () => void;
}) {
  const { t } = useTranslation('project');
  const [allowed, setAllowed] = useState(false);
  const [read, setRead] = useState<Impact | null>(null);
  return (
    <div className="steward-proposal">
      <p className="steward-proposal-head">
        <GitPullRequestArrow size={14} aria-hidden="true" />
        {t('steward.proposal', { summary: proposal.summary })}
      </p>
      {proposal.changes.length > 0 && (
        <ul>
          {proposal.changes.map((c, i) => (
            <li key={i}>{snapshot ? describeChange(c, snapshot) : c.kind}</li>
          ))}
        </ul>
      )}
      <Waiting ids={proposal.applies} pending={pending} label={t('steward.appliesWith')} />
      <Waiting ids={proposal.replaces} pending={pending} label={t('steward.replaces')} />
      {proposal.decided ? (
        <div className="steward-proposal-state">
          <Check size={14} aria-hidden="true" />
          {proposal.decided === 'applied'
            ? proposal.applied_version
              ? t('steward.applied', { version: proposal.applied_version })
              : t('steward.withdrawn')
            : t('steward.sentToReview')}
        </div>
      ) : (
        <>
          {canEdit && (
            <ImpactView
              projectId={projectId}
              changes={proposal.changes}
              applies={proposal.applies}
              onAllowed={setAllowed}
              onRead={setRead}
            />
          )}
          <div className="steward-proposal-actions">
            {canEdit && (
              <button
                type="button"
                className="draft-button accept"
                disabled={busy || !allowed || !read}
                onClick={() => read && onApply(read)}
              >
                {snapshot
                  ? t('steward.applyVersion', { version: snapshot.version + 1 })
                  : t('steward.apply')}
              </button>
            )}
            <button type="button" className="draft-button" disabled={busy} onClick={onReview}>
              {t('steward.sendToReview')}
            </button>
            {canEdit && (
              <EvaluationButton
                projectId={projectId}
                snapshot={snapshot}
                canEdit
                changes={proposal.changes}
                applies={proposal.applies}
              />
            )}
          </div>
        </>
      )}
    </div>
  );
}

/** What the steward said, as the markdown it writes: tables, lists, emphasis, code. */
// Drawn again only when its words change: a reply streaming in token by token redraws
// itself, not every message before it (each a markdown parse).
const Said = memo(function Said({ text }: { text: string }) {
  return (
    <div className="steward-text">
      <ModelMarkdown text={text} />
    </div>
  );
});

/**
 * What the steward asks the person to decide: each question's options to pick, or their
 * own words instead. The answers go back as the person's next message.
 */
function QuestionsView({
  questions,
  busy,
  onAnswer,
}: {
  questions: ChatQuestion[];
  busy: boolean;
  onAnswer: (text: string) => void;
}) {
  const { t } = useTranslation('project');
  const [picked, setPicked] = useState<string[][]>(() => questions.map(() => []));
  const [own, setOwn] = useState<string[]>(() => questions.map(() => ''));
  const answerOf = (i: number) => own[i].trim() || picked[i].join(', ');
  const complete = questions.every((_, i) => answerOf(i));
  const pick = (i: number, label: string, multiple: boolean) =>
    setPicked((all) =>
      all.map((chosen, j) => {
        if (j !== i) return chosen;
        if (!multiple) return [label];
        return chosen.includes(label) ? chosen.filter((l) => l !== label) : [...chosen, label];
      }),
    );
  return (
    <form
      className="steward-questions"
      onSubmit={(event) => {
        event.preventDefault();
        if (!complete || busy) return;
        onAnswer(questions.map((q, i) => `${q.header || q.question}: ${answerOf(i)}`).join('\n'));
      }}
    >
      {questions.map((q, i) => (
        <fieldset key={i} className="steward-question">
          <legend>
            {q.header && <small>{q.header}</small>}
            {q.question}
          </legend>
          {q.options.map((option) => {
            const chosen = picked[i].includes(option.label) && !own[i].trim();
            return (
              <button
                key={option.label}
                type="button"
                className="steward-option"
                aria-pressed={chosen}
                onClick={() => {
                  setOwn((all) => all.map((v, j) => (j === i ? '' : v)));
                  pick(i, option.label, q.multiple);
                }}
              >
                <strong>{option.label}</strong>
                {option.description && <small>{option.description}</small>}
              </button>
            );
          })}
          <input
            aria-label={t('steward.ownAnswer')}
            placeholder={t('steward.ownAnswer')}
            value={own[i]}
            onChange={(event) => {
              const value = event.target.value;
              setOwn((all) => all.map((v, j) => (j === i ? value : v)));
            }}
          />
        </fieldset>
      ))}
      <button type="submit" className="draft-button accept" disabled={!complete || busy}>
        {t('steward.answer')}
      </button>
    </form>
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
  chatId,
  onChatId,
  onDragStart,
  onFold,
  onClose,
}: {
  projectId: string;
  start: StewardStart;
  canEdit: boolean;
  /** The conversation shown; kept by the dock, so it outlives this panel. */
  chatId: string | null;
  onChatId: (id: string | null) => void;
  /** Moves the panel by its header. */
  onDragStart: (event: PointerEvent) => void;
  /** Folds the panel to its round mark. */
  onFold: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation('project');
  const queryClient = useQueryClient();
  const knowledge = useKnowledge(projectId);
  const pending = usePendingChanges(projectId);
  const [text, setText] = useState(start.seed ?? '');
  const composer = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const input = composer.current;
    if (!input) return;
    input.focus({ preventScroll: true });
    input.setSelectionRange(input.value.length, input.value.length);
  }, []);
  const [live, setLive] = useState<Live | null>(null);
  // The reply is said once it is whole, not word by word as it streams.
  const [replied, setReplied] = useState('');
  const observing = useRealtimeQuery(
    projectId,
    'knowledge_chat',
    keys.knowledge.chat(projectId, chatId),
    chatId ?? '',
    chatId !== null && live === null,
  );
  const earlier = useQuery({
    queryKey: keys.knowledge.chats(projectId),
    queryFn: () => chatApi.list(projectId),
    select: (data) =>
      start.about
        ? data.chats.filter(
            (c) => c.about?.kind === start.about!.kind && c.about.id === start.about!.id,
          )
        : data.chats,
  });
  const chat = useQuery({
    queryKey: keys.knowledge.chat(projectId, chatId),
    queryFn: () => chatApi.get(projectId, chatId!),
    enabled: chatId !== null && live === null,
    // A turn still running elsewhere (another tab) is recorded when it ends.
    refetchInterval: (query) => {
      const running = query.state.data?.status === 'thinking';
      return liveInterval(observing, running, running ? 2000 : false);
    },
  });
  const put = (next: KnowledgeChat) => {
    onChatId(next.id);
    queryClient.setQueryData(keys.knowledge.chat(projectId, next.id), next);
  };
  const settled = () => {
    void queryClient.invalidateQueries({ queryKey: keys.knowledge.chats(projectId) });
    void queryClient.invalidateQueries({ queryKey: keys.knowledge.changes(projectId) });
  };
  const send = useMutation({
    mutationFn: async (message: string) => {
      // What was said shows and the box empties at once; a runtime waking up takes a while.
      setText('');
      setReplied('');
      toEnd();
      setLive({ said: message, heard: false, text: '', tools: [], checks: [] });
      await talk({ projectId, message, chatId, about: chatId ? null : start.about }, (event) => {
        if (event.type === 'chat' || event.type === 'done') {
          put(event.chat);
          setLive((l) => l && { ...l, heard: true });
          const last = event.chat.messages.at(-1);
          if (event.type === 'done' && last?.role === 'assistant') {
            setReplied(t('steward.replied', { text: last.text }));
          }
        } else if (event.type === 'text') {
          setLive((l) => l && { ...l, text: l.text + event.text });
        } else if (event.type === 'tool') {
          setLive((l) => l && { ...l, tools: [...l.tools, event.name] });
        } else if (event.type === 'check') {
          setLive((l) => l && { ...l, checks: [...l.checks, event.check] });
        }
      });
    },
    onError: (_error, message) => {
      // Not heard: the words go back into the box, to send again.
      if (!live?.heard) setText((current) => current || message);
    },
    onSettled: () => {
      setLive(null);
      settled();
    },
  });
  const decide = useMutation({
    mutationFn: ({ index, apply, read }: { index: number; apply: boolean; read?: Impact }) =>
      apply
        ? chatApi.apply(projectId, chatId!, index, read ? reviewReading(read) : undefined)
        : chatApi.accept(projectId, chatId!, index),
    onSuccess: (next, { apply }) => {
      put(next);
      settled();
      if (apply) void queryClient.invalidateQueries({ queryKey: keys.knowledge.all(projectId) });
    },
  });
  const messages: ChatMessage[] = chat.data?.messages ?? [];
  const thinking = live !== null || chat.data?.status === 'thinking';
  // Followed while the reader is at the end; scrolled up, even while it streams, it stays.
  const {
    attach: followThread,
    atEnd,
    toEnd,
  } = useStickToBottom<HTMLDivElement>([
    messages.length,
    live?.said,
    live?.text,
    live?.tools.length,
    live?.checks.length,
  ]);
  const snapshot = knowledge.data?.snapshot;
  const about = chat.data?.about ?? (chatId ? null : start.about);

  return (
    <aside className="steward-panel" aria-label={t('steward.name')}>
      <header className="steward-head" onPointerDown={onDragStart}>
        <span className="steward-mark" aria-hidden="true">
          <Sparkles size={16} />
        </span>
        <span>
          <strong>{t('steward.name')}</strong>
          <small>{t('steward.tagline')}</small>
        </span>
        <button
          type="button"
          className="dialog-close"
          aria-label={t('steward.fold')}
          onClick={onFold}
        >
          <Minus size={18} aria-hidden="true" />
        </button>
        <button
          type="button"
          className="dialog-close"
          aria-label={t('close', { ns: 'common' })}
          onClick={onClose}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </header>
      {(earlier.data?.length ?? 0) > 0 && (
        <label className="steward-earlier">
          <span>{t('steward.earlier')}</span>
          <select value={chatId ?? ''} onChange={(event) => onChatId(event.target.value || null)}>
            <option value="">{t('steward.newChat')}</option>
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
          {t(`steward.about.${about.kind}`)} · <strong>{about.title}</strong>
        </p>
      )}
      <div ref={followThread} className="steward-thread">
        {chat.isError ? (
          <LoadError error={chat.error} compact onRetry={() => void chat.refetch()} />
        ) : (
          messages.length === 0 &&
          !thinking && <p className="steward-empty">{t('steward.empty')}</p>
        )}
        {messages.map((message, index) => (
          <div key={index} className="steward-message" data-role={message.role}>
            {message.checks.map((check, i) => (
              <CheckView key={i} check={check} />
            ))}
            {message.role === 'assistant' ? <Said text={message.text} /> : <p>{message.text}</p>}
            {message.questions.length > 0 && index === messages.length - 1 && !thinking && (
              <QuestionsView
                key={`${chatId}:${index}`}
                questions={message.questions}
                busy={send.isPending}
                onAnswer={(answer) => send.mutate(answer)}
              />
            )}
            {message.proposal && (
              <ProposalView
                projectId={projectId}
                proposal={message.proposal}
                snapshot={snapshot}
                pending={pending.data ?? []}
                canEdit={canEdit}
                busy={decide.isPending}
                onApply={(read) => decide.mutate({ index, apply: true, read })}
                onReview={() => decide.mutate({ index, apply: false })}
              />
            )}
          </div>
        ))}
        {live && !live.heard && (
          <div className="steward-message" data-role="user">
            <p>{live.said}</p>
          </div>
        )}
        {live && (
          <div className="steward-message" data-role="assistant">
            {live.tools.length > 0 && (
              <p className="steward-tools">
                {live.tools.map((name, i) => (
                  <span key={i}>{isTool(name) ? t(`steward.tools.${name}`) : name}</span>
                ))}
              </p>
            )}
            {live.checks.map((check, i) => (
              <CheckView key={i} check={check} />
            ))}
            {live.text && <Said text={live.text} />}
          </div>
        )}
        <p className="visually-hidden" role="status">
          {replied}
        </p>
        {thinking && (
          <p className="steward-thinking" role="status">
            <span className="activity-dot" aria-hidden="true" />
            {live && !live.heard
              ? t('steward.connecting')
              : live?.tools.length && isTool(live.tools[live.tools.length - 1])
                ? t('steward.working', {
                    tool: t(
                      `steward.tools.${live.tools[live.tools.length - 1] as (typeof TOOLS)[number]}`,
                    ),
                  })
                : t('steward.thinking')}
          </p>
        )}
        {chat.data?.status === 'failed' && (
          <p className="form-error" role="alert">
            {t('steward.failed', { error: jobError(chat.data.error) })}
          </p>
        )}
        {(send.isError || decide.isError) && (
          <p className="form-error" role="alert">
            {jobError((send.error ?? decide.error)?.message ?? '')}
          </p>
        )}
        <ToEndButton shown={!atEnd} onClick={toEnd} />
      </div>
      <form
        className="steward-composer"
        onSubmit={(event) => {
          event.preventDefault();
          if (text.trim() && !thinking) send.mutate(text.trim());
        }}
      >
        <textarea
          ref={composer}
          aria-label={t('steward.to')}
          rows={3}
          value={text}
          placeholder={t('steward.placeholder')}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              event.currentTarget.form?.requestSubmit();
            }
          }}
        />
        <button type="submit" aria-label={t('steward.send')} disabled={thinking || !text.trim()}>
          <ArrowUp size={17} aria-hidden="true" />
        </button>
      </form>
    </aside>
  );
}
