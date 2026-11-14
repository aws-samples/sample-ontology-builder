import type { TFunction } from 'i18next';
import {
  durationSeconds,
  stepMs,
  type LiveTurn,
  type ProgressEvent,
  type ProgressStep,
} from '../../lib/agentProgress';
import type { ChipStep } from './ProgressChips';
import { ThinkingIndicator } from '../../components/ThinkingIndicator';

// Which words name a step's target, in the order the server tries them
// (application/questions/agent_steps.py TEMPLATES); none: the step has no target.
const FILLED: Record<string, readonly string[]> = {
  understanding: [],
  retrying_model: [],
  checking_definition: ['metric', 'table'],
  choosing_service: [],
  reading_documents: ['document'],
  // These counts describe one internal split, not the whole request.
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

/** A step's short name in the reader's language, and the word it is about (if any). */
function named(t: TFunction<'agent'>, step: ProgressStep): { name: string; target?: string } {
  const slots = FILLED[step.step];
  if (!slots) return { name: step.text };
  const slot = slots.find((s) => s in step.words);
  const name = t(`steps.${step.step}.${slot ?? 'plain'}` as 'steps.understanding.plain');
  if (!slot) return { name };
  return { name, target: `'${String(step.words[slot])}'` };
}

/**
 * The steps a turn's stream told, as chips (or rows): each with its short name and its
 * time, the current one with what it is about. A step the stream has not closed is `now`.
 */
export function toldSteps(
  t: TFunction<'agent'>,
  progress: ProgressEvent,
  receivedAt: LiveTurn['receivedAt'],
  now: number,
): ChipStep[] {
  const history = progress.history.length ? progress.history : [progress];
  return history.map((step, index) => {
    const { name, target } = named(t, step);
    const last = index === history.length - 1;
    return {
      key: step.sequence,
      name,
      target: last ? target : undefined,
      state: last && !step.finished_at ? 'now' : 'done',
      seconds: t('seconds', { count: durationSeconds(stepMs(step, receivedAt, now)) }),
    };
  });
}

/** A running turn's steps as its stream tells them, in the one row of chips. */
export function AgentLiveProgress() {
  return <ThinkingIndicator />;
}
