import { useEffect, useState } from 'react';
import { ModelMarkdown, preloadMarkdown } from '../../components/ModelMarkdown';
import { locale } from '../../i18n';
import type { AgentTurn } from '../../lib/agentChat';
import type { LiveTurn } from '../../lib/agentProgress';
import type { Question } from '../../lib/questions';

const normalized = (text: string) => text.replace(/\s+/g, ' ').trim();

/** One persistent prose surface, from the first model token through tool calls and
 * the final answer. Published prefaces stay in place; only new prose is appended. */
export function AgentResponse({
  question,
  turn,
  live,
  mode = 'all',
}: {
  question: Question;
  turn: AgentTurn;
  live?: LiveTurn;
  mode?: 'all' | 'preface' | 'answer';
}) {
  const language = locale();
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
  if (!blocked && (!question.response_language || question.response_language === language))
    for (const line of turn.narration ?? [])
      if (line.source === 'agent') prefaces.set(line.sequence, line);
  if (!blocked)
    for (const line of live?.narration ?? [])
      if (line.source === 'agent' && line.language === language && line.turn_id === turn.id)
        prefaces.set(line.sequence, line);
  const before = Math.max(0, ...prefaces.keys());
  const draft = blocked ? '' : (turn.draft ?? '');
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
    (blocked && held.text)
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
    .map((line) => line.text.trim())
    .filter((text) => {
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
  const consumed =
    Boolean(pending.trim()) &&
    [...prefaces.values()].some(
      (line) =>
        line.sequence > held.before && normalized(line.text).startsWith(normalized(pending)),
    );
  const pendingVisible = Boolean(pending.trim()) && !consumed && !seen.has(normalized(pending));
  const current =
    question.status === 'chat' ? (question.answer?.message ?? '') : pendingVisible ? pending : '';
  const displayed = mode === 'answer' ? [] : parts;
  // Query intake and the accepted preface may arrive as separate events. Preserve
  // the already-public fragment in its original place during that handoff.
  if (
    mode === 'preface' &&
    held.placement === 'all' &&
    running &&
    !parts.length &&
    pendingVisible &&
    held.call === turn.model_calls
  )
    displayed.push(pending);
  if (mode !== 'preface' && current.trim() && (mode === 'answer' || !seen.has(normalized(current))))
    displayed.push(current);
  const text = displayed.join('\n\n');
  if (!text) return null;
  return (
    <div
      className={`answer-chat-text agent-prose${mode !== 'preface' && running && pendingVisible ? ' agent-response' : ''}`}
      aria-busy={running || undefined}
    >
      <ModelMarkdown text={text} animate={animated} />
    </div>
  );
}
