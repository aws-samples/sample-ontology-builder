import type { TFunction } from 'i18next';
import type { AgentTurn } from '../../lib/agentChat';
import { durationSeconds, type LiveTurn, type ProgressStep } from '../../lib/agentProgress';
import type { QueryStep } from '../../lib/questions';
import { questionActivity, stepActivity, type PathActivity } from './path-activity';

/**
 * One step of a turn's work as the screen says it, from what its stream or stored turn
 * told: its short name (the current-stage view), its sentence in its tense (the timeline),
 * when it began since the turn was received (server clocks; absent when only the order is
 * known) and the lines beneath it. Labels only: no ID, SQL or version reaches it.
 */
export type TraceStep = {
  key: string;
  /** The server's step code ('' where only a phase was observed). */
  step: string;
  name: string;
  activity?: PathActivity;
  title: string;
  state: 'done' | 'now' | 'failed';
  atMs?: number;
  details: TraceLine[];
};

/** A line beneath a step: what it read, or what was said while it ran (the agent's own
 * sentence, or a fact a data result decided). */
export type TraceLine = { text: string; source: 'read' | 'agent' | 'host' };

// Which words name a step's target, in the order the server tries them
// (application/questions/agent_steps.py TEMPLATES); none: the step has no target.
// reading_data counts (done/total) describe one internal split, not the whole request.
const FILLED: Record<string, readonly ('metric' | 'table' | 'document')[]> = {
  understanding: [],
  retrying_model: [],
  checking_definition: ['metric', 'table'],
  choosing_service: [],
  reading_documents: ['document'],
  reading_data: [],
  waiting_for_data: [],
  reviewing_results: [],
  composing: [],
  checking_answer: [],
  coverage_repair: [],
  preparing_knowledge: [],
  searching_schema: [],
  interpreting_question: [],
  checking_data_dates: [],
  running_query: [],
  verifying_result: [],
  finding_evidence: [],
};

const toolNames = new Set([
  'list_metrics',
  'get_metric',
  'describe_knowledge',
  'get_source_context',
  'list_document_collections',
  'get_document_collection',
  'read_collection_table',
  'list_documents',
  'search_documents',
  'get_document_knowledge',
  'get_document_evidence',
  'get_related_knowledge',
  'ask',
  'get_question',
  'reply',
  'clarify',
] as const);
type ToolName = typeof toolNames extends Set<infer T> ? T : never;
type Progress = NonNullable<AgentTurn['progress']>[number];
type Station = Progress & { name?: ToolName; failed: boolean; count: number };

export const queryStep = (step: string): QueryStep =>
  ['prepare', 'search', 'interpret', 'retry', 'data_clock', 'query', 'review', 'evidence'].includes(
    step,
  )
    ? (step as QueryStep)
    : 'interpret';

/** The phases a turn recorded, where no detailed step history reached the screen. */
function stations(turn: AgentTurn): Station[] {
  const progress: Progress[] = turn.progress?.length
    ? turn.progress
    : turn.calls.length
      ? turn.calls.map((call, index) => ({
          sequence: index + 1,
          phase: call.name === 'ask' || call.name === 'reply' ? 'query' : 'knowledge',
          call_id: call.id,
          stage: '',
          step: '',
        }))
      : [{ sequence: 1, phase: 'understand', call_id: '', stage: '', step: '' }];
  const found: Station[] = [];
  for (const step of progress) {
    const call = turn.calls.find((c) => c.id === step.call_id);
    const name = call && toolNames.has(call.name as ToolName) ? (call.name as ToolName) : undefined;
    const previous = found.at(-1);
    if (
      previous &&
      previous.call_id === step.call_id &&
      previous.phase === 'query' &&
      step.phase === 'query' &&
      previous.stage === step.stage &&
      previous.step === step.step
    ) {
      previous.step = step.step;
      continue;
    }
    if (
      previous &&
      name &&
      previous.name === name &&
      previous.phase === step.phase &&
      previous.step === step.step &&
      previous.call_id !== step.call_id
    ) {
      previous.count += 1;
      previous.failed ||= call?.status === 'failed';
    } else {
      found.push({ ...step, name, failed: call?.status === 'failed', count: 1 });
    }
  }
  return found;
}

function observedName(t: TFunction<'agent'>, step: Station): string {
  if (step.step === 'review') return t('query.review');
  if (step.phase === 'query') return t(`query.${queryStep(step.step)}`);
  return step.name && !['wait', 'compose'].includes(step.phase)
    ? t(`tools.${step.name}`)
    : t(`phases.${step.phase}.title`);
}

/** The lines a told step carries itself: the label of what it read. */
function wordLines(t: TFunction<'agent'>, step: ProgressStep): TraceLine[] {
  const slot = FILLED[step.step]?.find((s) => s in step.words);
  return slot
    ? [{ text: t(`trace.read.${slot}`, { label: String(step.words[slot]) }), source: 'read' }]
    : [];
}

type Said = { sequence: number; source: 'agent' | 'host'; text: string; at?: string | null };

/**
 * What the turn said in the reader's language: the lines stored with it (said in the
 * turn's language) and those its stream sent, a streamed line replacing its stored copy.
 */
function spokenLines(
  turn: AgentTurn,
  live: LiveTurn | undefined,
  turnLanguage: string,
  language: string,
): Said[] {
  const lines = new Map<number, Said>();
  if (turnLanguage === language)
    for (const line of turn.narration ?? []) lines.set(line.sequence, line);
  for (const line of live?.narration ?? [])
    if (line.turn_id === turn.id && line.language === language) lines.set(line.sequence, line);
  return [...lines.values()].sort((left, right) => left.sequence - right.sequence);
}

/** Lines said as the turn worked, each under the step under way when it was said. */
function placed(history: ProgressStep[], narration: readonly Said[]): Map<number, TraceLine[]> {
  const starts = history.map((step) => Date.parse(step.started_at));
  const lines = new Map<number, TraceLine[]>();
  for (const line of narration) {
    // A line without its time (stored before turns kept it) has no step to sit under.
    const at = line.at ? Date.parse(line.at) : NaN;
    if (Number.isNaN(at) || !line.text.trim()) continue;
    const index = Math.max(
      0,
      starts.findLastIndex((start) => start <= at),
    );
    lines.set(index, [
      ...(lines.get(index) ?? []),
      { text: line.text.trim(), source: line.source },
    ]);
  }
  return lines;
}

/**
 * The turn's steps, in order, with the times the server recorded. The detailed history
 * (stored with an ended turn, or streamed) wins; without it, the phases the turn kept,
 * untimed. A step the stream has not closed is `now` while the turn works; once it
 * ends, the last step of a failed or stopped turn is `failed` and the rest `done`.
 */
export function turnTrace(
  t: TFunction<'agent'>,
  turn: AgentTurn,
  live: LiveTurn | undefined,
  active: boolean,
  language: string,
): TraceStep[] {
  const interrupted =
    !active && (turn.cancel_requested || ['failed', 'cancelled'].includes(turn.status));
  const told = turn.progress_detail ?? live?.progress;
  if (told) {
    const history = told.history.length ? told.history : [told];
    const created = Date.parse(turn.created_at);
    // What was said is shown as the body shows it: not for a stopped or failed turn.
    const spoken =
      interrupted || turn.cancel_requested
        ? []
        : spokenLines(turn, live, told.language || 'ko', language);
    const said = placed(history, spoken);
    return history.map((step, index) => {
      const last = index === history.length - 1;
      const state =
        last && interrupted ? 'failed' : last && active && !step.finished_at ? 'now' : 'done';
      const known = step.step in FILLED;
      const slot = FILLED[step.step]?.find((s) => s in step.words);
      const activity = stepActivity(t, step);
      const name =
        activity?.name ??
        (known
          ? t(`steps.${step.step}.${slot ?? 'plain'}` as 'steps.understanding.plain')
          : step.text);
      const started = Date.parse(step.started_at);
      return {
        key: `told:${step.sequence}`,
        step: step.step,
        name,
        activity,
        title:
          state === 'failed'
            ? t('trace.unfinished', { name })
            : activity
              ? state === 'now'
                ? activity.description
                : name
              : known
                ? t(`trace.steps.${step.step}.${state}` as 'trace.steps.understanding.now')
                : step.text,
        state,
        atMs:
          Number.isNaN(started) || Number.isNaN(created)
            ? undefined
            : Math.max(0, started - created),
        details: [
          // The current batch stops being "in progress" as soon as the step
          // changes. Retain the cumulative read count with the resulting SQL.
          ...(activity?.detail && (state === 'now' || activity.key === 'direct_run')
            ? [{ text: activity.detail, source: 'host' as const }]
            : []),
          ...wordLines(t, step),
          ...(said.get(index) ?? []),
        ],
      };
    });
  }
  const found = stations(turn);
  return found.map((step, index) => {
    const last = index === found.length - 1;
    const activity = questionActivity(t, step.stage, step.step);
    const name = activity?.name ?? observedName(t, step);
    const state = active && last ? 'now' : step.failed || (interrupted && last) ? 'failed' : 'done';
    return {
      key: `phase:${step.sequence}`,
      step: step.step,
      name,
      activity,
      title: state === 'failed' ? t('trace.unfinished', { name }) : name,
      state,
      details:
        step.count > 1 ? [{ text: t('repeated', { count: step.count }), source: 'read' }] : [],
    };
  });
}

/** How long the turn took (or has taken), on the server's clock when it recorded one. */
export function turnMs(turn: AgentTurn, now: number): number {
  const total = turn.progress_detail?.total_ms;
  if (typeof total === 'number') return total;
  // Ended without its end time read yet: the last recorded step's end, not the clock.
  const lastStep = turn.progress_detail?.history.at(-1)?.finished_at;
  const ended = !['queued', 'running'].includes(turn.status);
  const end = turn.finished_at
    ? Date.parse(turn.finished_at)
    : ended && lastStep
      ? Date.parse(lastStep)
      : now;
  return Math.max(0, end - Date.parse(turn.created_at));
}

/** How long work took, or has taken so far: 4.8초, 24초, and from a minute up 2분 12초. */
export function timeText(t: TFunction<'agent'>, seconds: number): string {
  return seconds < 60
    ? t('seconds', { count: seconds })
    : t('minutes', { minutes: Math.floor(seconds / 60), seconds: Math.floor(seconds % 60) });
}

/** The turn's time, as exact as its steps say theirs. */
export function turnTime(t: TFunction<'agent'>, turn: AgentTurn, now: number): string {
  return timeText(t, durationSeconds(turnMs(turn, now)));
}

export const phaseActivity = {
  understand: 'activity.understanding',
  knowledge: 'activity.checking_definition',
  documents: 'activity.reading_documents',
  query: 'activity.running_query',
  review: 'activity.reviewing_results',
  compose: 'activity.composing',
  wait: 'activity.waiting_for_data',
} as const;

export const activityKeys = {
  understanding: 'activity.understanding',
  checking_definition: 'activity.checking_definition',
  choosing_service: 'activity.choosing_service',
  reading_documents: 'activity.reading_documents',
  reading_data: 'path.processing',
  waiting_for_data: 'activity.waiting_for_data',
  reviewing_results: 'activity.reviewing_results',
  composing: 'activity.composing',
  checking_answer: 'activity.checking_answer',
  coverage_repair: 'activity.coverage_repair',
  retrying_model: 'activity.retrying_model',
  prepare: 'activity.preparing_knowledge',
  search: 'activity.searching_schema',
  interpret: 'activity.interpreting_question',
  retry: 'activity.interpreting_question',
  data_clock: 'activity.checking_data_dates',
  query: 'activity.running_query',
  review: 'activity.verifying_result',
  evidence: 'activity.finding_evidence',
  preparing_knowledge: 'activity.preparing_knowledge',
  searching_schema: 'activity.searching_schema',
  interpreting_question: 'activity.interpreting_question',
  checking_data_dates: 'activity.checking_data_dates',
  running_query: 'activity.running_query',
  verifying_result: 'activity.verifying_result',
  finding_evidence: 'activity.finding_evidence',
} as const;
