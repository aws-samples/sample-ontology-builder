import { ChevronDown, RotateCcw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { motion, useReducedMotion } from 'motion/react';
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useNow } from '../../components/useNow';
import { locale } from '../../i18n';
import type { AgentConnection, AgentTurn } from '../../lib/agentChat';
import { stepMs, type LiveTurn } from '../../lib/agentProgress';
import { questionActivity } from './path-activity';
import { ThinkingIndicator } from '../../components/ThinkingIndicator';
import {
  CurrentCalculation,
  completedCalculationPlans,
  type PlanHeading,
} from './CurrentCalculation';
import { CurrentStage, type StageItem } from './CurrentStage';
import {
  activityKeys,
  phaseActivity,
  queryStep,
  timeText,
  turnTime,
  turnTrace,
} from './progress-trace';
import type { Question } from '../../lib/questions';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import './agent-turn.css';

/**
 * A turn's work, in place: the stage under way while it works, then one quiet line. Its
 * steps are read in the answer's 자세히 보기 (`onOpenProgress` opens it there).
 */
export function AgentTurnPanel({
  turn,
  onResume,
  connection,
  live,
  forceActive = false,
  onOpenProgress,
  persistent = false,
  previewContent,
  workQuestion,
  awaitingResults = false,
  beside,
}: {
  turn: AgentTurn;
  onResume: () => void;
  connection?: AgentConnection;
  /** What the turn's stream says it is doing: its steps, with their names and times. */
  live?: LiveTurn;
  forceActive?: boolean;
  /** Opens the answer's details on how it went; absent where no answer has details. */
  onOpenProgress?: () => void;
  /** A live exchange keeps this surface mounted when results and final prose arrive. */
  persistent?: boolean;
  /** Checked calculations, folded beneath the stage until certified for the answer. */
  previewContent?: ReactNode;
  workQuestion?: Question;
  /** The model finished, but the conversation is still loading its result records. */
  awaitingResults?: boolean;
  /** What can be done with the answer, on the row of the settled turn's one line. */
  beside?: ReactNode;
}) {
  const active =
    (forceActive || ['queued', 'running'].includes(turn.status)) && !turn.cancel_requested;
  const told = workQuestion ? undefined : (turn.progress_detail ?? live?.progress);
  const language = workQuestion?.response_language ?? told?.language;
  const lng =
    active && (language === 'ko' || language === 'ja' || language === 'en') ? language : undefined;
  const { t } = useTranslation('agent', { lng, useSuspense: false });
  const now = useNow(active);
  if (turn.withheld || workQuestion?.withheld) return null;
  // After a split, a child can still be running when its parent has ended.
  const endedAt = !workQuestion && turn.finished_at ? Date.parse(turn.finished_at) : now;
  const seconds = Math.max(0, Math.round((endedAt - Date.parse(turn.created_at)) / 1000));
  const reconnect = active && connection === 'disconnected';
  const currentStep = workQuestion
    ? workQuestion.step
    : (told?.history.at(-1)?.step ?? told?.step ?? turn.progress?.at(-1)?.step);
  const steps = turnTrace(t, turn, live, active, lng ?? locale());
  const current = workQuestion ? undefined : steps.at(-1);
  const path = awaitingResults
    ? undefined
    : workQuestion
      ? questionActivity(t, workQuestion.stage, workQuestion.step)
      : current?.activity;
  // A keepalive proves connectivity only. It never resets a step or advances it.
  const lastSignal = Math.max(live?.signalAt ?? 0, live?.receivedAt ?? 0);
  const quiet =
    !workQuestion && connection === 'live' && lastSignal > 0 && now - lastSignal > 35_000;
  const interrupted = turn.cancel_requested || ['failed', 'cancelled'].includes(turn.status);
  const status = interrupted
    ? turn.cancel_requested || turn.status === 'cancelled'
      ? 'cancelled'
      : 'failed'
    : turn.status === 'waiting'
      ? 'work.waiting'
      : 'completed';
  const settled: StageItem = {
    kind: 'settled',
    key: 'settled',
    tone: interrupted ? 'interrupted' : 'done',
    text: t('trace.summary', {
      status: t(status),
      count: steps.length,
      time: turnTime(t, turn, now),
    }),
    onOpen: onOpenProgress,
    openLabel: t('trace.open'),
  };
  const recovery = reconnect && (
    <div className="agent-connection" role="status">
      <span>{t('disconnected')}</span>
      <button type="button" onClick={onResume}>
        <RotateCcw size={13} aria-hidden="true" />
        {t('resume')}
      </button>
    </div>
  );
  if (persistent) {
    const activity =
      currentStep && currentStep in activityKeys
        ? activityKeys[currentStep as keyof typeof activityKeys]
        : (phaseActivity[turn.progress?.at(-1)?.phase as keyof typeof phaseActivity] ??
          'activity.understanding');
    const description = awaitingResults
      ? t('work.loadingResults')
      : (path?.description ?? t(activity));
    const name =
      path?.name ??
      current?.name ??
      (workQuestion?.step
        ? t(`query.${queryStep(workQuestion.step)}`)
        : t('steps.understanding.plain'));
    // Count from the server's elapsed values on receipt, not from the difference
    // between the machine's wall clock and a timestamp from a different clock.
    const timed =
      !awaitingResults &&
      live &&
      told === live.progress &&
      told &&
      !told.finished &&
      !told.finished_at &&
      told.turn_id === turn.id;
    const elapsed = timed
      ? t('path.stepTime', {
          time: timeText(t, Math.floor(stepMs(told, live.receivedAt, now) / 1000)),
        })
      : timeText(t, seconds);
    const total = timed
      ? t('path.totalTime', {
          time: timeText(
            t,
            Math.floor((told.turn_elapsed_ms + Math.max(0, now - live.receivedAt)) / 1000),
          ),
        })
      : undefined;
    // At most two lines beneath the name, each kept to one line: what the stage is for,
    // and the latest it read or a data result reported. What the agent said of this work
    // is its prose, drawn just above the stage (AnswerCard), not said again here.
    const read = (current?.details ?? []).filter((line) => line.source !== 'agent').at(-1);
    const detail = quiet ? t('path.quiet') : path ? path.detail : read?.text;
    const shown: StageItem = active
      ? {
          kind: 'stage',
          key: current?.key ?? path?.key ?? workQuestion?.step ?? 'start',
          state: 'now',
          name,
          lines: [
            { text: description, tone: 'lead' as const },
            ...(detail ? [{ text: detail }] : []),
          ],
          elapsed,
          total,
        }
      : settled;
    return (
      <section
        className="agent-turn agent-workspace"
        aria-label={t('work.title')}
        data-active={active || undefined}
        data-response-operation={active ? path?.key : undefined}
        data-response-step={active ? (currentStep ?? turn.progress?.at(-1)?.step) : undefined}
        data-response-sequence={active ? told?.sequence : undefined}
      >
        <CurrentStage
          shown={shown}
          announce={
            shown.kind === 'stage'
              ? [name, description, ...(quiet || path ? [detail] : [])].filter(Boolean).join(' · ')
              : settled.text
          }
          beside={beside}
        />
        {active && previewContent && <CheckedCalculations>{previewContent}</CheckedCalculations>}
        {recovery}
      </section>
    );
  }
  return (
    <div
      className="agent-turn"
      data-active={active || undefined}
      data-history={!active || undefined}
      data-response-step={active ? (currentStep ?? turn.progress?.at(-1)?.step) : undefined}
      data-response-sequence={active ? told?.sequence : undefined}
    >
      {active ? (
        <>
          <ThinkingIndicator
            activity={path?.name ?? current?.name}
            detail={
              quiet
                ? t('path.quiet')
                : (path?.detail ?? current?.details.find((line) => line.source === 'read')?.text)
            }
            elapsed={seconds >= 8 ? timeText(t, seconds) : undefined}
          />
          {(path || (currentStep && currentStep in activityKeys)) && (
            <p className="agent-work-note" aria-live="polite" aria-atomic="true">
              {path?.description ?? t(activityKeys[currentStep as keyof typeof activityKeys])}
            </p>
          )}
          <CurrentCalculation plans={turn.current_plans ?? []} />
        </>
      ) : (
        <CurrentStage shown={settled} announce={settled.text} />
      )}
      {recovery}
    </div>
  );
}

/**
 * Calculations checked while the turn still works (its documents' evidence pending):
 * folded beneath the stage, so they never stand in the thread as an answer card.
 */
function CheckedCalculations({ children }: { children: ReactNode }) {
  const { t } = useTranslation('agent');
  return (
    <details className="agent-checked-calculations">
      <summary>
        <span>{t('preview.folded')}</span>
        <ChevronDown size={12} aria-hidden="true" />
      </summary>
      <div className="agent-checked-calculations-body">{children}</div>
    </details>
  );
}

/** What the figures are read with, below the persistent introduction: of the results there
 * are and, while the turn works, of those still being calculated. */
export function AgentCalculationContext({
  turn,
  active,
  results,
  headings,
  still = false,
  snapshot,
}: {
  turn: AgentTurn;
  active: boolean;
  results: Question[];
  headings?: ReadonlyMap<string, PlanHeading>;
  /** Rows are read under it: it changes at once, so that they can be kept where they are. */
  still?: boolean;
  snapshot?: KnowledgeSnapshot;
}) {
  const { t } = useTranslation('agent');
  const completed = completedCalculationPlans(results, snapshot);
  const running = (active && turn.current_plans) || [];
  const done = new Set(running.length && !headings ? [] : completed.map((p) => p.question_id));
  const working = running.filter((plan) => !done.has(plan.question_id));
  const at = [...(headings?.keys() ?? [])];
  const plans = [...completed.filter((plan) => done.has(plan.question_id)), ...working].toSorted(
    (a, b) => at.indexOf(a.question_id) - at.indexOf(b.question_id),
  );
  // Read again after its answer, it comes folded; watched with one result, it stays as it is.
  const [restored] = useState(!active);
  const [seen, setSeen] = useState(Boolean(plans.length));
  if (plans.length && !seen) setSeen(true);
  if (
    turn.withheld ||
    turn.cancel_requested ||
    ['failed', 'cancelled'].includes(turn.status) ||
    (!seen && !plans.length)
  )
    return null;
  return (
    <GlidingHeight className="agent-workspace-context" still={still}>
      <CurrentCalculation
        plans={plans}
        completed={!active}
        folds={still || restored}
        running={new Set(working.map((plan) => plan.question_id))}
        headings={headings}
        of={headings?.size}
        empty={t(active ? 'calculation.updating' : 'calculation.unavailable')}
      />
    </GlidingHeight>
  );
}

/**
 * A block whose height glides to its content's, from nothing when it first appears: what
 * stands under it (the stage under way) slides down or up with it, never jumps a frame.
 * `still`: it takes its content's height at once.
 */
function GlidingHeight({
  className,
  still: settled,
  children,
}: {
  className: string;
  still: boolean;
  children: ReactNode;
}) {
  const reduced = useReducedMotion();
  const content = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(0);
  useLayoutEffect(() => {
    const el = content.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const measure = () => setHeight(el.getBoundingClientRect().height);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return (
    <motion.div
      className={className}
      data-still={settled || undefined}
      initial={{ height: 0, opacity: 0 }}
      animate={{ height, opacity: 1 }}
      transition={reduced ? { duration: 0 } : { duration: 0.45, ease: [0.16, 1, 0.3, 1] }}
      style={{ overflow: 'hidden' }}
    >
      <div ref={content} style={{ display: 'flow-root' }}>
        {children}
      </div>
    </motion.div>
  );
}
