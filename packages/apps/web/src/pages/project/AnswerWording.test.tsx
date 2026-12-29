import { act, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import i18n from '../../i18n';
import type { Question } from '../../lib/questions';
import type { AgentTurn } from '../../lib/agentChat';
import { AnswerWordingProject, answerTexts, applyWording } from './AnswerWording';
import { AnswerCard } from './AnswerCard';

const question: Question = {
  id: 'q',
  conversation_id: 'c',
  question: 'How many active vendors?',
  asked_at: '',
  finished_at: '',
  status: 'answered',
  error: '',
  term_answer: null,
  knowledge_added: null,
  remembered: [],
  response_language: 'en',
  answer: {
    question: 'How many active vendors?',
    status: 'answered',
    spec: null,
    sql: 'SELECT count(*) FROM vendors',
    columns: ['vendors'],
    rows: [['79']],
    notes: [],
    message: 'I used "active 공급업체" (unapproved), active_flag = true over 180 days.',
    reason_shown: 'I used "active 공급업체" (unapproved), active_flag = true over 180 days.',
    evidence: [
      {
        document_id: 'd',
        document: 'policy.html',
        kind: 'definition',
        text: '최근 6개월 이내 주문이 있는 활성 공급업체.',
        quote: 'An **active vendor** has orders.',
        segment: 5,
        about: 'active vendor',
      },
    ],
    clarification: null,
    knowledge_version: 5,
    elapsed_ms: {},
    scanned_bytes: 0,
  },
};
const translated = {
  message: 'I used "active vendor" (unapproved), active_flag = true over 180 days.',
  reason_shown: 'I used "active vendor" (unapproved), active_flag = true over 180 days.',
  'evidence.0.text': 'An active vendor with an order in the last 6 months.',
  'evidence.0.about': 'active vendor',
};
const show = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AnswerWordingProject.Provider value="p">
        <AnswerCard question={question} />
      </AnswerWordingProject.Provider>
    </QueryClientProvider>,
  );
afterEach(async () => {
  vi.unstubAllGlobals();
  await act(() => i18n.changeLanguage('ko'));
});

test.each([false, true])(
  'a canonical terminal host reply uses local messages without a model (agent: %s)',
  async (withAgent) => {
    const original: Question = {
      ...question,
      status: 'chat',
      answer: {
        ...question.answer!,
        status: 'chat',
        message: '대화를 찾을 수 없습니다.',
        reason_shown: '',
        evidence: [],
      },
    };
    const turn: AgentTurn = {
      id: original.id,
      conversation_id: original.conversation_id,
      status: 'completed',
      cancel_requested: false,
      created_at: '',
      finished_at: '',
      model_id: 'model',
      calls: [],
      question_ids: [],
      model_calls: 1,
      input_tokens: 0,
      output_tokens: 0,
      model_usd: 0,
      withheld: '',
    };
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <AnswerWordingProject.Provider value="p">
          <AnswerCard question={original} agent={withAgent ? { turn } : undefined} />
        </AnswerWordingProject.Provider>
      </QueryClientProvider>,
    );
    for (const [language, expected] of [
      ['en', 'The conversation could not be found.'],
      ['ja', '会話が見つかりません。'],
    ]) {
      await act(() => i18n.changeLanguage(language));
      await waitFor(() => expect(container).toHaveTextContent(expected));
      expect(container).not.toHaveTextContent(original.answer!.message);
    }
    expect(fetch).not.toHaveBeenCalled();
  },
);

test('saved mixed-language prose is really translated without changing results or source quotations', async () => {
  await i18n.changeLanguage('en');
  let finish: (r: Response) => void = () => {};
  const fetch = vi.fn(
    () =>
      new Promise<Response>((resolve) => {
        finish = resolve;
      }),
  );
  vi.stubGlobal('fetch', fetch);
  const { container } = show();
  expect(screen.getByRole('status')).toHaveTextContent('Translating');
  expect(container).not.toHaveTextContent('공급업체');
  await act(async () =>
    finish(Response.json({ language: 'en', original: answerTexts(question), translated })),
  );
  await userEvent.click(await screen.findByRole('button', { name: /Document evidence/ }));
  expect(screen.getByRole('dialog')).not.toHaveTextContent('공급업체');
  expect(await screen.findByText(translated['evidence.0.text'])).toBeInTheDocument();
  expect(container).toHaveTextContent(translated.message);
  expect(container).not.toHaveTextContent('공급업체');
  expect(container).toHaveTextContent('79');
  const request = fetch.mock.calls[0] as unknown as [string, RequestInit];
  expect(request[0]).toBe('/api/projects/p/chat/questions/q/wording');
  expect(JSON.parse(String(request[1].body))).toEqual({ language: 'en' });
  const displayed = applyWording(question, translated);
  expect(displayed.answer?.rows).toBe(question.answer?.rows);
  expect(displayed.answer?.sql).toBe(question.answer?.sql);
  expect(displayed.answer?.evidence?.[0].quote).toBe(question.answer?.evidence?.[0].quote);
  expect(question.answer?.message).toContain('공급업체');
});

test('translation failure is explicit and retry never resubmits the original question', async () => {
  await i18n.changeLanguage('en');
  let failed = true;
  const fetch = vi.fn(async () =>
    failed
      ? Response.json({ detail: 'Unavailable' }, { status: 503 })
      : Response.json({ language: 'en', original: answerTexts(question), translated }),
  );
  vi.stubGlobal('fetch', fetch);
  show();
  expect(await screen.findByRole('alert')).toHaveTextContent('Showing the original answer');
  failed = false;
  await userEvent.click(screen.getByRole('button', { name: 'Retry translation' }));
  await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  await userEvent.click(await screen.findByRole('button', { name: /Document evidence/ }));
  expect(screen.getByRole('dialog')).not.toHaveTextContent('공급업체');
  expect(await screen.findByText(translated['evidence.0.text'])).toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(2);
});

test('a wording pass for the requested language also hides original published sections', async () => {
  const original = 'Check the download network in the campaign.';
  const translated = '캠페인의 다운로드 네트워크를 확인하세요.';
  const sourceQuestion: Question = {
    ...question,
    status: 'chat',
    response_language: 'ko',
    answer: {
      ...question.answer!,
      status: 'chat',
      message: original,
      reason_shown: '',
      evidence: [],
    },
  };
  const turn: AgentTurn = {
    id: sourceQuestion.id,
    conversation_id: sourceQuestion.conversation_id,
    status: 'completed',
    cancel_requested: false,
    created_at: '',
    finished_at: '',
    model_id: 'model',
    calls: [],
    question_ids: [],
    model_calls: 2,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    withheld: '',
    published_sections: [
      {
        id: 'answer:0',
        index: 0,
        text: original,
        kinds: ['source'],
        references: [{ id: 'guide', kind: 'source', document_id: 'guide' }],
      },
    ],
  };
  let finish: (r: Response) => void = () => {};
  vi.stubGlobal(
    'fetch',
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          finish = resolve;
        }),
    ),
  );
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}>
      <AnswerWordingProject.Provider value="p">
        <AnswerCard question={sourceQuestion} agent={{ turn }} markdown />
      </AnswerWordingProject.Provider>
    </QueryClientProvider>,
  );
  expect(screen.getByRole('status')).toBeInTheDocument();
  expect(container).not.toHaveTextContent(original);
  expect(container.querySelector('[data-answer-section]')).toBeNull();
  await act(async () =>
    finish(
      Response.json({
        language: 'ko',
        original: answerTexts(sourceQuestion),
        translated: { message: translated },
      }),
    ),
  );
  await waitFor(() => expect(container).toHaveTextContent(translated));
  expect(container).not.toHaveTextContent(original);
  expect(container.querySelector('[data-answer-section]')).toBeNull();
});
