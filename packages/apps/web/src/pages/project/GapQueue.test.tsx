import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { signOutOf } from '../../app/auth';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Question } from '../../lib/questions';
import { AnswerFeedback } from './AnswerFeedback';
import { GapQueue } from './GapQueue';

afterEach(() => vi.unstubAllGlobals());

const gap = {
  key: 'gap-1',
  questions: [
    {
      id: 'q1',
      question: '활성 공급사는 몇 곳이야?',
      asked_at: '2026-11-19T00:00:00Z',
      signals: ['asked_back'],
    },
    {
      id: 'q2',
      question: '활성 공급사 수',
      asked_at: '2026-11-18T00:00:00Z',
      signals: ['asked_back'],
    },
  ],
  signals: { asked_back: 2 },
  missing: "'활성 공급사'가 어떤 공급사를 가리키는지",
  fix: 'term',
  set_aside: null,
};
const queue = { built_at: '2026-11-20T00:00:00Z', days: 14, read: 40, signalled: 2, gaps: [gap] };

const wrap = (ui: React.ReactNode) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      {ui}
    </QueryClientProvider>,
  );

test('the queue is gathered on asking, says what each group lacks, and a group is set aside with why', async () => {
  const user = userEvent.setup();
  const sent: { url: string; body: unknown }[] = [];
  let built = false;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      sent.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (url.endsWith('/gaps')) return Response.json(built ? queue : null);
      if (url.endsWith('/gaps/build')) {
        built = true;
        return Response.json(queue);
      }
      return Response.json({
        ...queue,
        gaps: [
          {
            ...gap,
            set_aside: { reason: '사업부마다 다름', by: 'alice', at: '2026-11-20T01:00:00Z' },
          },
        ],
      });
    }),
  );
  wrap(<GapQueue projectId="p1" snapshot={{} as KnowledgeSnapshot} />);
  await user.click(await screen.findByRole('button', { name: '지난 2주 질문에서 빈틈 모으기' }));
  const card = (await screen.findByText("'활성 공급사'가 어떤 공급사를 가리키는지")).closest('li')!;
  expect(within(card).getByText('질문 2')).toBeInTheDocument();
  expect(within(card).getByText('이 단어의 뜻')).toBeInTheDocument();
  expect(within(card).getByText('되물음 2')).toBeInTheDocument();
  await user.click(within(card).getByRole('button', { name: '이유를 달고 넘기기' }));
  await user.type(within(card).getByLabelText('넘기는 이유'), '사업부마다 다름');
  await user.click(within(card).getByRole('button', { name: '넘기기' }));
  expect(await screen.findByText('넘긴 이유: 사업부마다 다름')).toBeInTheDocument();
  expect(sent.at(-1)).toEqual({
    url: '/api/projects/p1/gaps/gap-1/set-aside',
    body: { reason: '사업부마다 다름' },
  });
  expect(screen.getByText('지금은 열린 빈틈이 없습니다.')).toBeInTheDocument();
});

test('a reader says an answer did not help, with what was missing, and can take it back', async () => {
  const user = userEvent.setup();
  const sent: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      sent.push(body);
      return Response.json({ helpful: body.helpful });
    }),
  );
  wrap(<AnswerFeedback question={{ id: 'q1', project_id: 'p1' } as Question} />);
  await user.click(screen.getByRole('button', { name: '도움이 안 됐어요' }));
  await user.type(screen.getByLabelText('무엇이 아쉬웠나요? (선택)'), '취소가 섞였어요');
  await user.click(screen.getByRole('button', { name: '알리기' }));
  expect(await screen.findByText(/알려 주셔서 고맙습니다/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '도움이 안 됐어요' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await user.click(screen.getByRole('button', { name: '도움이 안 됐어요' }));
  expect(sent).toEqual([
    { helpful: false, reason: '취소가 섞였어요' },
    { helpful: true, reason: '' },
  ]);
});

test('feedback that could not be sent says so, its reason kept to send again', async () => {
  const user = userEvent.setup();
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ detail: '질문을 찾을 수 없습니다.' }, { status: 404 })),
  );
  wrap(<AnswerFeedback question={{ id: 'q1', project_id: 'p1' } as Question} />);
  await user.click(screen.getByRole('button', { name: '도움이 안 됐어요' }));
  await user.type(screen.getByLabelText('무엇이 아쉬웠나요? (선택)'), '취소가 섞였어요');
  await user.click(screen.getByRole('button', { name: '알리기' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('보내지 못했습니다');
  expect(screen.getByLabelText('무엇이 아쉬웠나요? (선택)')).toHaveValue('취소가 섞였어요');
});

test('what is being written of an answer stays for this tab, and goes with the sign-in', async () => {
  const user = userEvent.setup();
  const ask = () => wrap(<AnswerFeedback question={{ id: 'q9', project_id: 'p1' } as Question} />);
  const field = () => screen.queryByLabelText('무엇이 아쉬웠나요? (선택)');
  const first = ask();
  await user.click(screen.getByRole('button', { name: '도움이 안 됐어요' }));
  await user.type(field()!, '합계가 다릅니다');
  first.unmount();
  const again = ask();
  expect(field()).toHaveValue('합계가 다릅니다');
  again.unmount();
  await signOutOf(
    { revokeTokens: async () => {}, removeUser: async () => {} },
    {
      auth: 'cognito',
      region: 'r',
      userPoolId: 'p',
      clientId: 'c',
      cognitoDomain: 'https://s.example',
    },
    () => {},
  );
  expect(JSON.stringify(sessionStorage)).not.toContain('합계');
  ask();
  expect(field()).toBeNull();
});

test('what was missing is written in the row the card gives it, and Escape puts it away unsent', async () => {
  const user = userEvent.setup();
  const send = vi.fn();
  vi.stubGlobal('fetch', send);
  const row = document.body.appendChild(document.createElement('div'));
  wrap(<AnswerFeedback question={{ id: 'q1', project_id: 'p1' } as Question} row={row} />);
  const button = screen.getByRole('button', { name: '도움이 안 됐어요' });
  await user.click(button);
  const field = within(row).getByLabelText('무엇이 아쉬웠나요? (선택)');
  expect(field).toHaveFocus();
  expect(button.closest('.answer-feedback')).not.toContainElement(field);
  await user.type(field, '취소가 섞였어요');
  // The first Escape of a word still being composed belongs to the keyboard.
  fireEvent.keyDown(field, { key: 'Escape', isComposing: true });
  expect(field).toBeInTheDocument();
  await user.keyboard('{Escape}');
  expect(button).toHaveFocus();
  expect(button).toHaveAttribute('aria-expanded', 'false');
  await waitFor(() => expect(row).toBeEmptyDOMElement());
  // What was written waits, and nothing was sent.
  await user.click(button);
  expect(within(row).getByLabelText('무엇이 아쉬웠나요? (선택)')).toHaveValue('취소가 섞였어요');
  expect(send).not.toHaveBeenCalled();
  row.remove();
});
