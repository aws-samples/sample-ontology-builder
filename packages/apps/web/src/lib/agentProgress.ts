import type { Question } from './questions';
import { observeCalculationPreview } from './calculation-preview-clock';

// The agent stream's two additive events (docs/engineering/agents.md): what the turn is
// doing now, and a data result nothing left in the turn can change. A connection that
// reconnects is sent both again; what the screen holds is the same either way.

export type ProgressStep = {
  sequence: number;
  step: string;
  text: string;
  words: Record<string, string | number>;
  started_at: string;
  finished_at: string | null;
  elapsed_ms: number;
};

export type ProgressEvent = ProgressStep & {
  type: 'progress';
  turn_id: string;
  language: string;
  turn_elapsed_ms: number;
  finished: boolean;
  first_result_ms: number | null;
  total_ms: number | null;
  history: ProgressStep[];
};

export type ResultReadyEvent = {
  type: 'result_ready';
  turn_id: string;
  part_id: string;
  call_id: string;
  index: number;
  of: number;
  ready_at: string;
  elapsed_ms: number;
  question: Question;
};

export type CalculationReadyEvent = {
  type: 'calculation_ready';
  turn_id: string;
  part_id: string;
  call_id: string;
  preview_id: string;
  ready_at: string;
  elapsed_ms: number;
  question: Question;
};

/** A sentence kept as the turn works: the agent's own words before a tool call, or a fact a
 * data result decided (source host). Lines accumulate in `sequence` order, each once. */
export type NarrationEvent = {
  type: 'narration';
  turn_id: string;
  sequence: number;
  source: 'agent' | 'host';
  kind: string;
  text: string;
  words: Record<string, string | number>;
  language: string;
  at: string;
  final: boolean;
};

export type LiveEvent = ProgressEvent | ResultReadyEvent | CalculationReadyEvent | NarrationEvent;

/** A transport signal has no step or timing of its own. */
export type LiveUpdate = LiveEvent | { type: 'working'; turn_id: string };

/** A turn as its stream told it: the current step, when it came, and its settled parts. */
export type LiveTurn = {
  progress?: ProgressEvent;
  /** Client clock when `progress` arrived: elapsed times count on from it, not the server's. */
  receivedAt: number;
  /** Client clock of the latest transport signal. Does not reset the step clock. */
  signalAt?: number;
  /** Settled parts in the order they are shown; a part once placed keeps its place. */
  ready: ResultReadyEvent[];
  previews?: CalculationReadyEvent[];
  /** Narration lines so far, in order; a replayed line (same sequence) replaces its copy. */
  narration?: NarrationEvent[];
};

const EMPTY: LiveTurn = { receivedAt: 0, ready: [] };

/**
 * The turn after one event. A narration line is added (accumulated, never replaced by the
 * next). A step replaces the one before it (an older sequence, as a
 * reconnect may replay, is ignored); a part is kept once, by `part_id`, in arrival order.
 */
export function advanceLive(held: LiveTurn | undefined, event: LiveUpdate, now: number): LiveTurn {
  const live = held ?? EMPTY;
  if (event.type === 'working') return { ...live, signalAt: now };
  if (event.type === 'progress') {
    const previous = live.progress;
    if (previous && previous.sequence > event.sequence) return live;
    if (previous?.finished && !event.finished) return live;
    return { ...live, progress: event, receivedAt: now };
  }
  if (event.type === 'narration') {
    const kept = (live.narration ?? []).filter((line) => line.sequence !== event.sequence);
    const narration = [...kept, event].sort((a, b) => a.sequence - b.sequence);
    return { ...live, narration };
  }
  if (event.type === 'calculation_ready') {
    // The transport also observes before retaining events. Replays cannot extend it.
    observeCalculationPreview(event.question);
    const previous = live.previews?.find((item) => item.part_id === event.part_id);
    if (previous && (previous.question.revision ?? 0) > (event.question.revision ?? 0)) return live;
    return {
      ...live,
      previews: [...(live.previews ?? []).filter((item) => item.part_id !== event.part_id), event],
    };
  }
  if (live.ready.some((part) => part.part_id === event.part_id)) return live;
  // Keep arrival order: a later part must not push a visible result down the page.
  return { ...live, ready: [...live.ready, event] };
}

/** How long a step took, or has taken so far (counted on from when it was received). */
export function stepMs(step: ProgressStep, receivedAt: number, now: number): number {
  return step.finished_at ? step.elapsed_ms : step.elapsed_ms + Math.max(0, now - receivedAt);
}

/** Seconds as the step list says them: tenths under ten seconds, whole seconds after. */
export function durationSeconds(ms: number): number {
  const seconds = Math.max(0, ms) / 1000;
  return seconds < 10 ? Math.round(seconds * 10) / 10 : Math.round(seconds);
}
