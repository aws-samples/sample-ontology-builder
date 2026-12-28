import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { PassedOnReport } from '../../lib/fallthroughs';
import { FallthroughDialog, FallthroughReport, pathsTaken } from './FallthroughDialog';
import { keys } from '../../lib/query-keys';

afterEach(() => vi.unstubAllGlobals());

const example = (id: string, question: string, engine: string) => ({
  question_id: id,
  question,
  asked_at: '',
  engine,
  reason: '',
});

const report: PassedOnReport = {
  asked: 20,
  passed_on: 7,
  groups: [
    {
      name: '',
      kind: 'empty',
      count: 2,
      answered_by: { '': 2 },
      examples: [example('q3', 'kiosk visitors', '')],
    },
    {
      name: 'share within each group',
      kind: 'shape',
      count: 5,
      answered_by: { ontop: 3, direct: 1, '': 1 },
      examples: [
        example('q1', 'VIP share of each channel', 'ontop'),
        example('q2', 'returns share', 'direct'),
      ],
    },
  ],
};

test('every question asked is counted once by the path that answered it', () => {
  expect(pathsTaken(report)).toEqual({ queryspec: 13, ontop: 3, direct: 1, none: 3 });
});

test('answer improvement shows loading until the request completes, without an empty-state flash', async () => {
  let finish!: (response: Response) => void;
  vi.stubGlobal(
    'fetch',
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          finish = resolve;
        }),
    ),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <FallthroughReport projectId="p1" />
    </QueryClientProvider>,
  );
  expect(screen.getByRole('status')).toHaveTextContent('질문과 답변 결과를 모으고 있습니다');
  expect(screen.queryByText(/아직 모인 질문이 없습니다/)).toBeNull();
  await act(async () => finish(Response.json(report)));
  expect(await screen.findByText('35%')).toBeVisible();
  expect(screen.queryByRole('status')).toBeNull();
});

test('a refresh shows its progress while keeping the previous report visible', async () => {
  let finish!: (response: Response) => void;
  vi.stubGlobal(
    'fetch',
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          finish = resolve;
        }),
    ),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(keys.fallthroughs('p1', 'merged'), report);
  render(
    <QueryClientProvider client={client}>
      <FallthroughReport projectId="p1" />
    </QueryClientProvider>,
  );
  expect(screen.getByText('35%')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('최신 내용을 불러오고 있습니다');
  await act(async () => finish(Response.json(report)));
  await waitFor(() => expect(screen.queryByRole('status')).toBeNull());
  expect(screen.getByText('35%')).toBeVisible();
});

test('a failed request replaces the loading indicator with its error', async () => {
  let finish!: (response: Response) => void;
  vi.stubGlobal(
    'fetch',
    vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          finish = resolve;
        }),
    ),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <FallthroughReport projectId="p1" />
    </QueryClientProvider>,
  );
  expect(screen.getByRole('status')).toBeVisible();
  await act(async () => finish(Response.json({ detail: 'Report unavailable' }, { status: 503 })));
  expect(await screen.findByRole('alert')).toHaveTextContent('Report unavailable');
  expect(screen.queryByRole('status')).toBeNull();
});

test('what the QuerySpec could not say comes most met first, the first opened as where to look', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json(report)),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <FallthroughDialog projectId="p1" open onClose={() => {}} />
    </QueryClientProvider>,
  );
  const dialog = await screen.findByRole('dialog', { name: '정의로 계산하지 못한 질문' });
  expect(await within(dialog).findByText('35%')).toBeInTheDocument();
  // Each way of answering in plain words, the engine's own name behind it, and how many:
  // not told by its colour alone.
  const ways = within(within(dialog).getAllByRole('list')[0]).getAllByRole('listitem');
  expect(ways.map((way) => way.textContent)).toEqual([
    expect.stringMatching(/^지식의 정의로 계산 \(QuerySpec\)\d+$/),
    expect.stringMatching(/^지식 그래프로 조회 \(Ontop\)\d+$/),
    expect.stringMatching(/^AI가 직접 쓴 SQL로 계산\d+$/),
    '답하지 못함3',
  ]);
  const [first, second] = within(dialog)
    .getAllByRole('button', { expanded: undefined })
    .filter((b) => b.hasAttribute('aria-expanded'));
  expect(first).toHaveTextContent('share within each group');
  expect(first).toHaveTextContent('먼저 볼 유형');
  // What answered them is said in words to a screen reader.
  expect(first).toHaveTextContent('지식 그래프로 조회 3, AI가 직접 쓴 SQL로 계산 1, 답하지 못함 1');
  expect(first).toHaveAttribute('aria-expanded', 'true');
  expect(within(dialog).getByText('VIP share of each channel')).toBeVisible();
  expect(second).toHaveAttribute('aria-expanded', 'false');
  expect(within(dialog).getByText('kiosk visitors')).not.toBeVisible();
  await userEvent.click(second);
  expect(second).toHaveAttribute('aria-expanded', 'true');
  expect(within(dialog).getByText('kiosk visitors')).toBeVisible();
});
