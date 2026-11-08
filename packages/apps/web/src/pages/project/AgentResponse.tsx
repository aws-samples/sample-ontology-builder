import { FileText } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ModelMarkdown, preloadMarkdown } from '../../components/ModelMarkdown';
import { locale } from '../../i18n';
import type { AgentTurn, PublishedAnswerSection } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import type { Question } from '../../lib/questions';
import {
  sectionDocuments,
  type DocumentReference,
  type DocumentReferenceSelection,
} from './document-references';
import './document-references.css';

const normalized = (text: string) => text.replace(/\s+/g, ' ').trim();

export function draftIsConsumed(
  prefaces: Iterable<{ sequence: number; text: string }>,
  draft: string,
  before: number,
) {
  return (
    Boolean(draft.trim()) &&
    [...prefaces].some(
      (line) => line.sequence > before && normalized(line.text).startsWith(normalized(draft)),
    )
  );
}

/** One persistent prose surface, from the first model token through tool calls and
 * the final answer. Published prefaces stay in place; only new prose is appended. */
export function AgentResponse({
  question,
  turn,
  live,
  mode = 'all',
  prefaceThrough,
  citations,
  hostReply,
}: {
  question: Question;
  turn: AgentTurn;
  live?: LiveTurn;
  mode?: 'all' | 'preface' | 'answer';
  /** Narration already above a result; later narration belongs below that result. */
  prefaceThrough?: number;
  citations?: DocumentReferenceSelection;
  /** A completed reply that exactly repeats a canonical host notice. */
  hostReply?: string;
}) {
  const { t } = useTranslation('agent');
  const language = locale();
  const sameLanguage = !question.response_language || question.response_language === language;
  const running = question.status === 'running';
  const blocked = Boolean(
    question.withheld ||
    turn.withheld ||
    question.cancel_requested ||
    turn.cancel_requested ||
    question.status === 'failed' ||
    question.status === 'cancelled' ||
    turn.status === 'failed' ||
    turn.status === 'cancelled',
  );
  const prefaces = new Map<number, { sequence: number; text: string }>();
  if (!blocked && sameLanguage)
    for (const line of turn.narration ?? [])
      if (line.source === 'agent') prefaces.set(line.sequence, line);
  if (!blocked)
    for (const line of live?.narration ?? [])
      if (line.source === 'agent' && line.language === language && line.turn_id === turn.id)
        prefaces.set(line.sequence, line);
  const before = Math.max(0, ...prefaces.keys());
  const draft = blocked || !sameLanguage ? '' : (turn.draft ?? '');
  const sections =
    !blocked && sameLanguage && mode !== 'preface' ? (turn.published_sections ?? []) : [];
  const [held, setHeld] = useState({
    call: turn.model_calls,
    text: draft,
    before,
    placement: mode,
  });
  const [animated, setAnimated] = useState(running);
  if (running && !animated) setAnimated(true);
  if (
    (draft && (draft !== held.text || turn.model_calls !== held.call)) ||
    ((blocked || !sameLanguage) && held.text)
  ) {
    const newResponse =
      turn.model_calls !== held.call || !held.text || !draft.startsWith(held.text);
    setHeld({
      call: turn.model_calls,
      text: draft,
      before: newResponse ? before : held.before,
      placement: newResponse ? mode : held.placement,
    });
  }
  useEffect(() => {
    if (running && !blocked) preloadMarkdown();
  }, [running, blocked]);
  if (blocked) return null;

  const seen = new Set<string>();
  const parts = [...prefaces.values()]
    .sort((a, b) => a.sequence - b.sequence)
    .map((line) => ({ ...line, text: line.text.trim() }))
    .filter(({ text }) => {
      const key = normalized(text);
      if (!key || seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  // The draft can clear one event before its preface or final Answer arrives. Keep
  // that already-public text within the same model call, never across abandoned calls.
  const pending =
    draft || (held.call === turn.model_calls || turn.status === 'completed' ? held.text : '');
  // A completed preface can be longer than the last streamed fragment. It consumes
  // that fragment, but never a later model response that happens to start the same way.
  const consumed = draftIsConsumed(prefaces.values(), pending, held.before);
  const pendingVisible =
    sameLanguage && Boolean(pending.trim()) && !consumed && !seen.has(normalized(pending));
  const current = sections.length
    ? ''
    : question.status === 'chat'
      ? (hostReply ?? question.answer?.message ?? '')
      : pendingVisible
        ? pending
        : '';
  const displayed = parts
    .filter(({ sequence }) =>
      mode === 'all'
        ? true
        : mode === 'preface'
          ? prefaceThrough === undefined || sequence <= prefaceThrough
          : prefaceThrough !== undefined && sequence > prefaceThrough,
    )
    .map(({ text }) => text);
  // Query intake and the accepted preface may arrive as separate events. Preserve
  // the already-public fragment in its original place during that handoff.
  if (
    mode === 'preface' &&
    prefaceThrough === undefined &&
    held.placement === 'all' &&
    running &&
    !parts.length &&
    pendingVisible &&
    held.call === turn.model_calls
  )
    displayed.push(pending);
  if (mode !== 'preface' && current.trim() && !seen.has(normalized(current)))
    displayed.push(current);
  const text = displayed.join('\n\n');
  if (!text && !sections.length) return null;
  return (
    <div
      className={`answer-chat-text agent-prose${mode !== 'preface' && running && (pendingVisible || sections.length) ? ' agent-response' : ''}`}
      aria-busy={running || undefined}
    >
      {text && <ModelMarkdown key="prose" text={text} animate={animated} />}
      {sections.map((section, index) => {
        const basis = section.kinds.join(':');
        const previous = sections[index - 1]?.kinds.join(':');
        return (
          <PublishedSection
            key={section.id}
            section={section}
            animate={animated}
            citations={citations}
            documents={citations ? sectionDocuments(section, citations.documents) : []}
            label={
              previous !== basis
                ? section.kinds.map((kind) => t(`basis.${kind}`)).join(' · ')
                : undefined
            }
          />
        );
      })}
    </div>
  );
}

/** Only a newly mounted, complete section fades in. Its text and DOM stay put when
 * later snapshots append sections or the final answer/evidence arrives. */
function PublishedSection({
  section,
  label,
  animate,
  documents,
  citations,
}: {
  section: PublishedAnswerSection;
  label?: string;
  animate: boolean;
  documents: DocumentReference[];
  citations?: DocumentReferenceSelection;
}) {
  const { t } = useTranslation('project');
  return (
    <div
      className={`agent-answer-section${animate ? ' agent-answer-section-arrived' : ''}`}
      data-answer-section={section.id}
    >
      {label && (
        <div className="agent-answer-basis">
          <FileText size={13} aria-hidden="true" />
          <span>{label}</span>
        </div>
      )}
      <ModelMarkdown text={section.text} animate={animate} stagger />
      {citations && documents.length > 0 && (
        <span className="agent-document-citations" role="group" aria-label={t('evidence.button')}>
          {documents.map((document) => (
            <button
              key={document.id}
              type="button"
              className="agent-document-citation"
              title={document.name}
              aria-label={t('documentAnswer.openReference', {
                number: document.number,
                name: document.name,
              })}
              aria-haspopup="dialog"
              aria-controls={citations.dialogId}
              aria-expanded={citations.selectedId === document.id}
              onClick={() => citations.onSelect(document.id)}
            >
              [{document.number}]
            </button>
          ))}
        </span>
      )}
    </div>
  );
}
