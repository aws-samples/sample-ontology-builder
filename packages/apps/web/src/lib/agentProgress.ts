import type { Question } from './questions';

// The agent stream's two additive events (docs/AGENT-PROGRESS-EVENTS.md): what the turn is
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

export type LiveEvent = ProgressEvent | ResultReadyEvent | NarrationEvent;

/** A turn as its stream told it: the current step, when it came, and its settled parts. */
export type LiveTurn = {
  progress?: ProgressEvent;
  /** Client clock when `progress` arrived: elapsed times count on from it, not the server's. */
  receivedAt: number;
  /** Settled parts in the order they are shown; a part once placed keeps its place. */
  ready: ResultReadyEvent[];
  /** Narration lines so far, in order; a replayed line (same sequence) replaces its copy. */
  narration?: NarrationEvent[];
};

const EMPTY: LiveTurn = { receivedAt: 0, ready: [] };

/**
 * The turn after one event. A narration line is added (accumulated, never replaced by the
 * next). A step replaces the one before it (an older sequence, as a
 * reconnect may replay, is ignored); a part is kept once, by `part_id`. Parts of one call
 * sit together in `index` order, calls in the order their first part came.
 */
export function advanceLive(held: LiveTurn | undefined, event: LiveEvent, now: number): LiveTurn {
  const live = held ?? EMPTY;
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
  if (live.ready.some((part) => part.part_id === event.part_id)) return live;
  const calls = [...new Set(live.ready.map((part) => part.call_id))];
  if (!calls.includes(event.call_id)) calls.push(event.call_id);
  const ready = [...live.ready, event].sort(
    (a, b) => calls.indexOf(a.call_id) - calls.indexOf(b.call_id) || a.index - b.index,
  );
  return { ...live, ready };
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
