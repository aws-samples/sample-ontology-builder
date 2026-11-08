import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import i18n from '../i18n';
import { ApiError, setUnauthorizedHandler } from './api';
import {
  answersStream,
  askStreamed,
  setAnswerer,
  streamed,
  type AnswerEvent,
  type Following,
} from './answerStream';
import type { Question } from './questions';

const ARN = 'arn:aws:bedrock-agentcore:ap-northeast-2:123456789012:runtime/knoria_answerer-x';
const again = vi.fn();

const running = {
  id: 'q1',
  conversation_id: 'c1',
  question: '7월 매출',
  asked_at: '2026-10-07T00:00:00Z',
  finished_at: null,
  status: 'running',
  stage: '',
  step: '',
  tried: [],
  answer: null,
  error: '',
  term_answer: null,
  knowledge_added: null,
} as Question;
const answered = { ...running, status: 'not_answerable', error: '모르는 표입니다.' } as Question;

/** The events as AgentCore streams them, a line split across chunks. */
function sse(events: unknown[]) {
  const bytes = new TextEncoder().encode(
    events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(''),
  );
  return new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(bytes.slice(0, 33));
        controller.enqueue(bytes.slice(33));
        controller.close();
      },
    }),
    { headers: { 'content-type': 'text/event-stream' } },
  );
}

function served(response: Response | (() => Promise<Response>)) {
  const fetched = vi.fn(async () => (typeof response === 'function' ? response() : response));
  vi.stubGlobal('fetch', fetched);
  return fetched;
}

function following() {
  const seen: { accepted: string[]; changed: AnswerEvent[]; ended: string[] } = {
    accepted: [],
    changed: [],
    ended: [],
  };
  const follow: Following = {
    accepted: (q) => seen.accepted.push(q.id),
    changed: (_, event) => seen.changed.push(event),
    ended: (q) => seen.ended.push(q.id),
  };
  return { seen, follow };
}

beforeEach(() => {
  again.mockClear();
  setUnauthorizedHandler(again);
});

afterEach(() => {
  vi.unstubAllGlobals();
  setAnswerer(undefined, undefined);
  setUnauthorizedHandler(() => {});
});

test('questions stream only when config names the answerer and turns answerStream on', () => {
  setAnswerer(undefined, true);
  expect(answersStream()).toBe(false);
  setAnswerer(ARN, false);
  expect(answersStream()).toBe(false);
  setAnswerer(ARN, undefined);
  expect(answersStream()).toBe(false);
  setAnswerer(ARN, true);
  expect(answersStream()).toBe(true);
});

test('a question is taken as recorded, then its steps and its answer follow, then it ends', async () => {
  setAnswerer(ARN, true);
  const stage = { type: 'stage', stage: 'queryspec', step: 'query', tried: [] };
  const answer = { type: 'answer', question_id: 'q1', answer: null, question: answered };
  const fetched = served(
    sse([
      { type: 'accepted', question_id: 'q1', question: running },
      stage,
      { type: 'working' },
      { type: 'text', text: '모르는 표입니다.' },
      answer,
      { type: 'done', question_id: 'q1' },
    ]),
  );
  const { seen, follow } = following();
  const taken = await askStreamed({ projectId: 'p1', question: '7월 매출' }, follow);
  expect(taken).toEqual(running);
  await vi.waitUntil(() => seen.ended.length > 0);
  expect(seen).toEqual({ accepted: ['q1'], changed: [stage, answer], ended: ['q1'] });
  expect(again).not.toHaveBeenCalled();

  const [url, init] = fetched.mock.calls[0] as unknown as [string, RequestInit];
  expect(url).toBe(`/answerer/runtimes/${encodeURIComponent(ARN)}/invocations?qualifier=DEFAULT`);
  expect(JSON.parse(String(init.body))).toEqual({
    response_language: 'ko',
    project_id: 'p1',
    question: '7월 매출',
    conversation_id: null,
  });
  const headers = init.headers as Record<string, string>;
  expect(headers.accept).toBe('text/event-stream');
  // A session of its own per project, beside the steward's, held by the same browser.
  expect(headers['X-Amzn-Bedrock-AgentCore-Runtime-Session-Id']).toMatch(
    /^knoria-answerer-p1-[\w-]{36}$/,
  );
});

test('a reply to a question asked back is sent as one', async () => {
  setAnswerer(ARN, true);
  const fetched = served(sse([{ type: 'accepted', question_id: 'q2', question: running }]));
  const { follow } = following();
  await askStreamed(
    { projectId: 'p1', replyTo: 'q1', reply: { option: 0, remember: true } },
    follow,
  );
  const [, init] = fetched.mock.calls[0] as unknown as [string, RequestInit];
  expect(JSON.parse(String(init.body))).toEqual({
    response_language: 'ko',
    project_id: 'p1',
    reply_to: 'q1',
    reply: { option: 0, remember: true },
  });
});

test('an HTTP 401 signs in again and keeps the runtime refusal contract', async () => {
  setAnswerer(ARN, true);
  served(new Response('Unauthorized', { status: 401 }));
  const { seen, follow } = following();
  const refused = askStreamed({ projectId: 'p1', question: '7월 매출' }, follow);
  await expect(refused).rejects.toBeInstanceOf(ApiError);
  await expect(refused).rejects.toMatchObject({
    status: 401,
    message: i18n.t('project:page.answererUnreachable'),
  });
  expect(again).toHaveBeenCalledOnce();
  expect(seen).toEqual({ accepted: [], changed: [], ended: [] });
});

test('a streamed 401 before acceptance signs in again and rejects with the server refusal', async () => {
  setAnswerer(ARN, true);
  served(
    sse([
      { type: 'error', code: 'auth.required', status: 401, message: '로그인이 필요합니다.' },
      { type: 'accepted', question_id: 'q1', question: running },
    ]),
  );
  const { seen, follow } = following();
  const refused = askStreamed({ projectId: 'p1', question: '7월 매출' }, follow);
  await expect(refused).rejects.toBeInstanceOf(ApiError);
  await expect(refused).rejects.toMatchObject({ status: 401, message: '로그인이 필요합니다.' });
  expect(again).toHaveBeenCalledOnce();
  expect(seen).toEqual({ accepted: [], changed: [], ended: [] });
});

test.each([403, 409, 500])(
  'a streamed %i before acceptance rejects without signing in again',
  async (status) => {
    setAnswerer(ARN, true);
    served(
      sse([
        {
          type: 'error',
          code: 'answerer.refused',
          message: '질문을 처리할 수 없습니다.',
          status,
        },
      ]),
    );
    const { seen, follow } = following();
    const refused = askStreamed({ projectId: 'p1', question: '7월 매출' }, follow);
    await expect(refused).rejects.toBeInstanceOf(ApiError);
    await expect(refused).rejects.toMatchObject({ status, message: '질문을 처리할 수 없습니다.' });
    expect(again).not.toHaveBeenCalled();
    expect(seen).toEqual({ accepted: [], changed: [], ended: [] });
  },
);

test.each([401, 500])(
  'a streamed %i after acceptance keeps the question and ends it for an API read',
  async (status) => {
    setAnswerer(ARN, true);
    served(
      sse([
        { type: 'accepted', question_id: 'q1', question: running },
        { type: 'error', code: 'answerer.failed', message: 'lost', status, question_id: 'q1' },
      ]),
    );
    const { seen, follow } = following();
    await expect(askStreamed({ projectId: 'p1', question: '7월 매출' }, follow)).resolves.toEqual(
      running,
    );
    await vi.waitUntil(() => seen.ended.length > 0);
    expect(seen).toEqual({ accepted: ['q1'], changed: [], ended: ['q1'] });
    expect(again).toHaveBeenCalledTimes(status === 401 ? 1 : 0);
  },
);

test('an unreachable runtime or empty stream refuses the question', async () => {
  setAnswerer(ARN, true);
  const { follow } = following();
  served(new Response('', { status: 502 }));
  await expect(askStreamed({ projectId: 'p1', question: 'x' }, follow)).rejects.toBeInstanceOf(
    ApiError,
  );
  served(sse([]));
  await expect(askStreamed({ projectId: 'p1', question: 'x' }, follow)).rejects.toThrow();
  expect(again).not.toHaveBeenCalled();
});

test('a step is put on the question held, and the answer is the question as stored', () => {
  const stepped = streamed(running, {
    type: 'stage',
    stage: 'ontop',
    step: '',
    tried: ['queryspec'],
  });
  expect(stepped).toEqual({ ...running, stage: 'ontop', step: '', tried: ['queryspec'] });
  expect(
    streamed(stepped, { type: 'answer', question_id: 'q1', answer: null, question: answered }),
  ).toBe(answered);
  expect(streamed(running, { type: 'working' })).toBe(running);
});

test('a question names the model its asker picked', async () => {
  setAnswerer(ARN, true);
  const fetched = served(
    sse([
      {
        type: 'accepted',
        question_id: 'q1',
        question: running,
        model_id: 'global.anthropic.claude-opus-5-5',
        model_fell_back: false,
      },
    ]),
  );
  const { follow } = following();
  await askStreamed(
    { projectId: 'p1', question: '7월 매출', modelId: 'global.anthropic.claude-opus-5-5' },
    follow,
  );
  const [, init] = fetched.mock.calls[0] as unknown as [string, RequestInit];
  expect(JSON.parse(String(init.body))).toEqual({
    response_language: 'ko',
    project_id: 'p1',
    question: '7월 매출',
    conversation_id: null,
    model_id: 'global.anthropic.claude-opus-5-5',
  });
});

test('a question stopped on the screen stays stopped through the steps still streamed', () => {
  const stopped = { ...running, status: 'cancelled', cancel_requested: true } as Question;
  expect(streamed(stopped, { type: 'stage', stage: 'direct', step: '', tried: [] })).toBe(stopped);
  const kept = { ...stopped, finished_at: '2026-10-07T00:00:05Z' } as Question;
  expect(
    streamed(stopped, { type: 'answer', question_id: 'q1', answer: null, question: kept }),
  ).toBe(kept);
});
