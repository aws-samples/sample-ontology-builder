import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { Answer } from '../../lib/questions';
import { VerifyAnswer } from './AnswerVerification';
import { waitUntil } from '../../test-wait';

afterEach(() => vi.unstubAllGlobals());

const answer = { engine: 'queryspec', sql: 'SELECT 1' } as Answer;
const wrap = (ui: React.ReactNode) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      {ui}
    </QueryClientProvider>,
  );

test('an answer the QuerySpec gave can be confirmed too: it is what a change rereads', async () => {
  const verify = vi.fn();
  wrap(<VerifyAnswer projectId="p" answer={answer} onVerify={verify} />);
  await userEvent.click(
    screen.getByRole('button', { name: '이 답이 맞아요 · 확인한 답으로 남기기' }),
  );
  expect(verify).toHaveBeenCalledOnce();
});

test('a confirmed answer whose reference case was taken away says so and keeps it again', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({ verified: [{ id: 'v1', question_id: 'q1' }], unpaired: ['v1'] }),
    ),
  );
  const verify = vi.fn();
  wrap(<VerifyAnswer projectId="p" answer={answer} verifiedId="v1" onVerify={verify} />);
  expect(screen.getByText(/확인한 답: 비슷한 질문에 참고하고/)).toBeInTheDocument();
  await userEvent.click(
    await screen.findByRole('button', { name: '기준 질문이 없습니다 · 다시 남기기' }),
  );
  expect(verify).toHaveBeenCalledOnce();
});

test('a confirmed answer with its case kept offers nothing more, and a reader sees no lookup', async () => {
  const fetched = vi.fn(async () => Response.json({ verified: [], unpaired: [] }));
  vi.stubGlobal('fetch', fetched);
  const { rerender } = wrap(
    <VerifyAnswer projectId="p" answer={answer} verifiedId="v1" onVerify={() => {}} />,
  );
  await waitUntil(() => expect(fetched).toHaveBeenCalledOnce());
  expect(screen.queryByRole('button')).toBeNull();
  rerender(
    <QueryClientProvider client={new QueryClient()}>
      <VerifyAnswer projectId="p" answer={answer} verifiedId="v1" />
    </QueryClientProvider>,
  );
  expect(fetched).toHaveBeenCalledOnce();
});
