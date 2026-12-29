import i18n, { locale } from '../i18n';
import { invocationsOf, invokeRuntime, runtimeSession } from './agentcore';
import type { Answer, ClarifyReply, Engine, Question, Step } from './questions';
import type { AgentConnection, AgentTurn } from './agentChat';
import type { LiveEvent, LiveUpdate } from './agentProgress';

// A question asked of the answerer (knoria_answerer), streamed while it is answered: its
// steps as they happen, then the answer as stored. Mirrors knoria_answerer/stream.py.
// Without it (config.json naming no answerer, or answerStream off) a question is asked of
// the API and polled (questions.ts).

export type AnswerEvent =
  | { type: 'agent_turn'; turn: AgentTurn }
  | LiveEvent
  | {
      type: 'accepted';
      question_id: string;
      question: Question;
      /** The model it is answered with; fell back: the one asked for is not a choice. */
      model_id: string;
      model_fell_back: boolean;
    }
  | { type: 'stage'; stage: Engine | ''; step: Step | ''; tried: Engine[] }
  | { type: 'working' }
  | { type: 'text'; text: string }
  | { type: 'answer'; question_id: string; answer: Answer | null; question: Question }
  | { type: 'done'; question_id: string }
  | { type: 'error'; code: string; message: string; status?: number; question_id?: string };

/**
 * A question asked, in a conversation or a new one; or a question asked back, answered.
 * `modelId`: the model its asker picked (none: the default; a reply: its question's).
 */
export type AskInput =
  | { projectId: string; question: string; conversationId?: string | null; modelId?: string }
  | { projectId: string; replyTo: string; reply: ClarifyReply; modelId?: string };

let invocations: string | null = null;

/**
 * Questions are streamed from the answerer when config.json names its runtime and turns
 * answerStream on; else they are asked of the API and polled.
 */
export function setAnswerer(arn: string | undefined, on: boolean | undefined) {
  invocations = arn && on ? invocationsOf('answerer', arn) : null;
}

export const answersStream = () => invocations !== null;

function payload(input: AskInput) {
  const model = {
    response_language: locale(),
    ...(input.modelId ? { model_id: input.modelId } : {}),
  };
  if ('replyTo' in input) {
    return { project_id: input.projectId, reply_to: input.replyTo, reply: input.reply, ...model };
  }
  return {
    project_id: input.projectId,
    question: input.question,
    conversation_id: input.conversationId ?? null,
    ...model,
  };
}

/** The question as an event leaves it: its step while it runs, then as stored. A question
 * stopped meanwhile stays stopped on the screen until its stored answer comes. */
export function streamed(question: Question, event: AnswerEvent): Question {
  if (event.type === 'stage') {
    if (question.status !== 'running') return question;
    return { ...question, stage: event.stage, step: event.step, tried: event.tried };
  }
  if (event.type === 'answer') return event.question;
  return question;
}

export type Following = {
  /** Isolate a resumed connection from replay captured before an access change. */
  accessEpoch?: symbol;
  agent?: (turn: AgentTurn) => void;
  /** An agent turn's current step, or one of its data results settled before its words. */
  live?: (event: LiveUpdate) => void;
  connection?: (question: Question, state: AgentConnection) => void;
  /** The question as recorded, the moment the answerer takes it. */
  accepted?: (question: Question) => void;
  /** A step, or the answer, of the question taken (`streamed` makes it of the one held). */
  changed: (question: Question, event: AnswerEvent) => void;
  /** The stream ended, its answer come or not: the question is read from the API again. */
  ended: (question: Question) => void;
};

/**
 * Ask the answerer, resolved with the question as recorded once it is taken; the stream is
 * read on after it, each step and the answer given to `follow`. A stream that fails before
 * the question is taken rejects, as a POST refused does; one that fails after it ends, and
 * the question, kept by the answerer whatever happens to the stream, is read from the API.
 */
export function askStreamed(input: AskInput, follow: Following): Promise<Question> {
  if (invocations === null) return Promise.reject(new Error('the answerer is not configured'));
  const url = invocations;
  return new Promise<Question>((resolve, reject) => {
    let taken: Question | null = null;
    invokeRuntime<AnswerEvent>(
      url,
      runtimeSession('answerer', input.projectId),
      payload(input),
      (event) => {
        if (event.type === 'accepted') {
          taken = event.question;
          follow.accepted?.(taken);
          resolve(taken);
        } else if (taken && (event.type === 'stage' || event.type === 'answer')) {
          follow.changed(taken, event);
        }
      },
      i18n.t('project:page.answererUnreachable'),
    ).then(
      () => {
        if (taken) follow.ended(taken);
        else reject(new Error(i18n.t('project:page.answererUnreachable')));
      },
      (error: unknown) => {
        if (taken) follow.ended(taken);
        else reject(error);
      },
    );
  });
}
