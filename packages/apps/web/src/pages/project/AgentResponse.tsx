import { FileText } from 'lucide-react';
import { useContext, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ModelMarkdown, preloadMarkdown } from '../../components/ModelMarkdown';
import { AnswerReport, ExplainedResults } from './AnswerReport';
import { DrawnTables, UnderDrawnTables } from './RepeatedTables';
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

type Narration = Pick<NonNullable<AgentTurn['narration']>[number], 'sequence' | 'kind' | 'text'>;

/** The body and folded history read the same currently authorized public narration. */
export function publicNarration(
  question: Question,
  turn: AgentTurn | undefined,
  live: LiveTurn | undefined,
  language: string,
): Narration[] {
  if (
    !turn ||
    question.withheld ||
    turn.withheld ||
    question.cancel_requested ||
    turn.cancel_requested ||
    ['failed', 'cancelled'].includes(question.status) ||
    ['failed', 'cancelled'].includes(turn.status)
  )
    return [];
  const lines = new Map<number, Narration>();
  if (!question.response_language || question.response_language === language)
    for (const line of turn.narration ?? [])
      if (line.source === 'agent') lines.set(line.sequence, line);
  for (const line of live?.narration ?? [])
    if (line.source === 'agent' && line.language === language && line.turn_id === turn.id)
      lines.set(line.sequence, line);
  return [...lines.values()].sort((left, right) => left.sequence - right.sequence);
}

export function isCompletedResultUpdate(
  line: Narration,
  question: Question,
  turn: AgentTurn | undefined,
  prefaceThrough: number | undefined,
) {
  return (
    prefaceThrough !== undefined &&
    line.sequence > prefaceThrough &&
    line.kind === 'preface' &&
    question.status === 'chat' &&
    Boolean(question.answer) &&
    turn?.status === 'completed'
  );
}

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

/** `text` without a word just begun after a finished sentence: a draft that stopped at
 * the first letters of its next sentence (it then called a tool) shows the sentences it
 * finished, never "…겠습니다.\n\n지". Words within a sentence stay as they stream. */
export function wholeWords(text: string): string {
  const begun = /^([\s\S]*[.!?。…](?:\s+)|[\s\S]*\n\s*)(\S+)$/.exec(text);
  return begun && begun[1].trim() ? begun[1].trimEnd() : text;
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
  const explained = useContext(ExplainedResults) !== null;
  const drawn = useContext(DrawnTables).length > 0;
  const language = locale();
  const sameLanguage = !question.response_language || question.response_language === language;
  // Data drafts can still be revised during answer review. Only the public
  // narration, published sections and final Question belong in the answer.
  const dataReply = Boolean(
    question.parts?.length ||
    turn.question_ids.length ||
    turn.calls.some((call) => ['ask', 'reply', 'get_question'].includes(call.name)),
  );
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
  const prefaces = publicNarration(question, turn, live, language);
  const before = Math.max(0, ...prefaces.map((line) => line.sequence));
  const draft = blocked || !sameLanguage ? '' : (turn.draft ?? '');
  const sections =
    !blocked && sameLanguage && mode !== 'preface' ? (turn.published_sections ?? []) : [];
  const [held, setHeld] = useState({
    call: turn.model_calls,
    text: draft,
    before,
    placement: mode,
    dataReply,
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
      dataReply: newResponse ? dataReply : held.dataReply,
    });
  }
  useEffect(() => {
    if (running && !blocked) preloadMarkdown();
  }, [running, blocked]);
  if (blocked) return null;

  const parts = prefaces
    .map((line) => ({ ...line, text: line.text.trim() }))
    .filter(({ text }) => Boolean(text));
  const seen = new Set(parts.map((line) => normalized(line.text)));
  // The draft can clear one event before its preface or final Answer arrives. Keep
  // that already-public text within the same model call, never across abandoned calls.
  const pending =
    draft || (held.call === turn.model_calls || turn.status === 'completed' ? held.text : '');
  // A completed preface can be longer than the last streamed fragment. It consumes
  // that fragment, but never a later model response that happens to start the same way.
  const consumed = draftIsConsumed(prefaces, pending, held.before);
  const pendingVisible =
    sameLanguage &&
    Boolean(pending.trim()) &&
    !consumed &&
    !seen.has(normalized(pending)) &&
    // Preserve a pre-tool introduction already shown in this same model call,
    // but never put a later calculation draft into that introduction's surface.
    (!dataReply || (!held.dataReply && held.call === turn.model_calls));
  // While it streams, a word is shown once it is whole: a draft that stops mid-word (its
  // next sentence begun, then a tool called) shows up to the last whole word, never "지".
  const whole = running ? wholeWords(pending) : pending;
  const current = sections.length
    ? ''
    : question.status === 'chat'
      ? (hostReply ?? question.answer?.message ?? '')
      : pendingVisible
        ? whole
        : '';
  const bodySeen = new Set<string>();
  const bodyParts = parts
    .filter((line) => !isCompletedResultUpdate(line, question, turn, prefaceThrough))
    .filter(({ text }) => {
      const key = normalized(text);
      if (bodySeen.has(key)) return false;
      bodySeen.add(key);
      return true;
    });
  const displayed = bodyParts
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
    held.call === turn.model_calls &&
    whole
  )
    displayed.push(whole);
  if (mode !== 'preface' && current.trim() && !bodySeen.has(normalized(current)))
    displayed.push(current);
  const text = displayed.join('\n\n');
  if (!text && !sections.length) return null;
  return (
    <div
      className={`answer-chat-text agent-prose${mode !== 'preface' && running && (pendingVisible || sections.length) ? ' agent-response' : ''}`}
      aria-busy={running || undefined}
    >
      {text && (
        <ModelMarkdown
          key="prose"
          layout={
            explained &&
            sameLanguage &&
            !running &&
            mode === 'answer' &&
            !sections.length &&
            !hostReply
              ? AnswerReport
              : drawn && !running
                ? UnderDrawnTables
                : undefined
          }
          text={text}
          animate={animated && !(dataReply && mode === 'answer')}
        />
      )}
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
      <ModelMarkdown text={section.text} animate={animate} stagger layout={UnderDrawnTables} />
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
