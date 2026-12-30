import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import type { FullResult, Question } from '../../lib/questions';
import { waitUntil } from '../../test-wait';
import { AnswerExplorer } from './AnswerExplorer';

const cut = { code: 'answer.truncated', params: { limit: 1000 }, text: '' };
const rows = [
  ['a, b', '-5'],
  ['=1+1', '12345678901234567890.123'],
];

function asked(answer: Record<string, unknown> = {}): Question {
  return {
    id: 'q1',
    question: '모든 주문',
    status: 'answered',
    answer: {
      question: '모든 주문',
      status: 'answered',
      engine: 'direct',
      spec: null,
      sql: 'SELECT memo, amount FROM dw.orders LIMIT 1001',
      columns: ['메모', '금액'],
      column_types: ['varchar', 'decimal(38,3)'],
      rows,
      total_rows: 1500,
      notes: [cut],
      message: '',
      clarification: null,
      knowledge_version: 4,
      elapsed_ms: {},
      scanned_bytes: 0,
      ...answer,
    },
  } as unknown as Question;
}

const none: FullResult = { status: 'none', url: '', filename: '', error: '' };
const ready: FullResult = {
  status: 'ready',
  rows: 1502,
  size_bytes: 10,
  url: 'https://kept.example/rows.csv?signed=1',
  filename: '모든 주문.csv',
  error: '',
};

/** The API's route of the file: what each asking is answered, the last answer again and again. */
function served(...answers: (FullResult | { status: number; detail: string })[]) {
  const calls: { method: string; body: unknown }[] = [];
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    expect(url).toBe('/api/projects/p1/questions/q1/full-result');
    calls.push({
      method: init?.method ?? 'GET',
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    });
    const answer = answers.length > 1 ? answers.shift()! : answers[0];
    return typeof answer.status === 'number'
      ? new Response(JSON.stringify({ detail: (answer as { detail: string }).detail }), {
          status: answer.status,
        })
      : new Response(JSON.stringify(answer), { status: 200 });
  });
  vi.stubGlobal('fetch', fetch);
  return calls;
}

let client: QueryClient;
let saved: { href: string; download: string }[];
let blobs: Blob[];

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  saved = [];
  blobs = [];
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    saved.push({ href: this.href, download: this.download });
  });
  vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => {
    blobs.push(blob as Blob);
    return 'blob:shown';
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
});

afterEach(async () => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  await i18n.changeLanguage('ko');
});

const show = (question = asked()) =>
  render(
    <QueryClientProvider client={client}>
      <AnswerExplorer question={question} projectId="p1" open onClose={() => {}} />
    </QueryClientProvider>,
  );

const whole = '전체 1,500행 내려받기';
const press = (name: string) => userEvent.click(screen.getByRole('button', { name }));
const said = () => screen.getByRole('status').textContent;

test.each([
  ['all of its rows are here', { notes: [], total_rows: undefined }],
  ['it keeps the newest', { notes: [{ ...cut, code: 'answer.truncated_newest' }] }],
])('an answer the screen did not cut is downloaded as before: %s', async (_, answer) => {
  const calls = served(none);
  show(asked(answer));
  expect(screen.queryByRole('button', { name: /내려받기$/ })).toBeNull();
  await press('CSV 받기 (Excel)');
  expect(saved).toEqual([{ href: 'blob:shown', download: '모든 주문.csv' }]);
  expect(calls).toEqual([]);
});

test.each([
  ['ko', whole, '전체 행 내려받기'],
  ['en', 'Download all 1,500 rows', 'Download all rows'],
  ['ja', '全 1,500 行をダウンロード', 'すべての行をダウンロード'],
])(
  'a cut answer names all of its rows in %s, and how many where they were counted',
  async (language, counted, uncounted) => {
    await i18n.changeLanguage(language);
    const { unmount } = show();
    expect(screen.getByRole('button', { name: counted })).toBeInTheDocument();
    unmount();
    show(asked({ total_rows: undefined }));
    expect(screen.getByRole('button', { name: uncounted })).toBeInTheDocument();
  },
);

test('pressed, every row is asked for with the titles on the screen, waited for and saved', async () => {
  const running: FullResult = { ...none, status: 'running' };
  const calls = served(running, running, ready);
  show();
  // There before anything is said in it, or a screen reader would not say it.
  expect(said()).toBe('');
  await press(whole);
  const button = screen.getByRole('button', { name: whole });
  expect(said()).toBe('전체 결과를 만들고 있습니다. 행이 많으면 몇 분 걸립니다.');
  expect(button).toHaveAttribute('aria-disabled', 'true');
  expect(button).toHaveFocus();
  // Pressed again while it is made, it is not asked for again.
  await press(whole);
  expect(calls.filter((call) => call.method === 'POST')).toEqual([
    { method: 'POST', body: { columns: ['메모', '금액'] } },
  ]);
  expect(saved).toEqual([]);

  await waitUntil(() => expect(saved).toHaveLength(1));
  expect(saved).toEqual([{ href: ready.url, download: '모든 주문.csv' }]);
  // As many as the file holds, which the data may have more of by now.
  expect(said()).toBe('지금 데이터로 다시 조회한 1,502행을 파일에 담았습니다.');
  expect(button).not.toHaveAttribute('aria-disabled');
  const asks = calls.length;

  // Pressed once more, the same file is saved again by an address of its own.
  await press(whole);
  await waitUntil(() => expect(saved).toHaveLength(2));
  expect(calls.slice(asks).map((call) => call.method)).toContain('POST');
});

test('the keyboard asks for it, stops it, and is left where it was', async () => {
  const calls = served({ ...none, status: 'running' }, { ...none, status: 'cancelled' });
  show();
  screen.getByRole('button', { name: whole }).focus();
  await userEvent.keyboard('{Enter}');
  const stop = await screen.findByRole('button', { name: '중지' });
  await userEvent.tab();
  expect(stop).toHaveFocus();
  await userEvent.keyboard(' ');
  await waitUntil(() => expect(said()).toBe('전체 결과 만들기를 멈췄습니다.'));
  expect(calls.map((call) => call.method)).toContain('DELETE');
  expect(screen.queryByRole('button', { name: '중지' })).toBeNull();
  expect(screen.getByRole('button', { name: whole })).toHaveFocus();
  expect(saved).toEqual([]);
  // The rows on the screen are still theirs to take.
  await press('보이는 2행만 받기');
  expect(new TextDecoder().decode(await blobs[0].arrayBuffer())).toBe(
    `메모,금액\n"a, b",-5\n'=1+1,12345678901234567890.123`,
  );
});

test('stopped just as it was made, it is not saved unasked', async () => {
  served({ ...none, status: 'running' }, ready);
  show();
  await press(whole);
  await userEvent.click(await screen.findByRole('button', { name: '중지' }));
  await waitUntil(() => expect(said()).toContain('1,502행'));
  expect(saved).toEqual([]);
});

test.each([
  [
    'ko',
    whole,
    '이 답의 SQL로 모든 행을 빠짐없이 다시 조회할 수 있다고 확인하지 못해 전체 결과를 만들지 않습니다.',
    '보이는 2행만 받기',
  ],
  [
    'en',
    'Download all 1,500 rows',
    "We could not confirm that running this answer's SQL again returns every row, so the full result is not prepared.",
    'Download only the 2 rows shown',
  ],
  [
    'ja',
    '全 1,500 行をダウンロード',
    'この回答の SQL ですべての行を漏れなく再取得できると確認できないため、全件の結果は作成しません。',
    '表示中の 2 行だけをダウンロード',
  ],
])(
  'one with no whole result says why in %s, and gives the rows shown',
  async (language, name, why, shown) => {
    await i18n.changeLanguage(language);
    const calls = served({
      status: 409,
      detail:
        '[full_result.unproved] 이 답의 SQL로 모든 행을 빠짐없이 다시 조회할 수 있다고 확인하지 못해 전체 결과를 만들지 않습니다.',
    });
    show();
    await press(name);
    await waitUntil(() => expect(said()).toBe(why));
    // Not asked about again: nothing is being made.
    expect(calls.map((call) => call.method)).toEqual(['POST']);
    await press(shown);
    expect(saved).toEqual([{ href: 'blob:shown', download: '모든 주문.csv' }]);
  },
);

test('a run that failed says why, and is asked for again', async () => {
  const calls = served(
    { ...none, status: 'running' },
    {
      ...none,
      status: 'failed',
      error: '[full_result.failed] 전체 결과를 만들지 못했습니다. 잠시 뒤 다시 시도해 주세요.',
    },
    ready,
  );
  show();
  await press(whole);
  await waitUntil(() =>
    expect(said()).toBe('전체 결과를 만들지 못했습니다. 잠시 뒤 다시 시도해 주세요.'),
  );
  expect(screen.getByRole('button', { name: '보이는 2행만 받기' })).toBeInTheDocument();
  expect(saved).toEqual([]);
  await press(whole);
  await waitUntil(() => expect(saved).toHaveLength(1));
  expect(calls.filter((call) => call.method === 'POST')).toHaveLength(2);
  expect(screen.queryByRole('button', { name: '보이는 2행만 받기' })).toBeNull();
});

test('one the reader may no longer read says so and is asked about no more', async () => {
  const calls = served(
    { ...none, status: 'running' },
    { status: 403, detail: '이 답이 읽은 데이터를 지금 권한으로는 볼 수 없습니다.' },
  );
  show();
  await press(whole);
  await waitUntil(() =>
    expect(said()).toBe('이 답이 읽은 데이터를 지금 권한으로는 볼 수 없습니다.'),
  );
  const before = calls.length;
  await new Promise((resolve) => setTimeout(resolve, 2_500));
  expect(calls).toHaveLength(before);
  expect(screen.queryByRole('button', { name: '중지' })).toBeNull();
});

test('looked at again while it is made, it goes on, and is not saved unasked', async () => {
  served({ ...none, status: 'running' }, { ...none, status: 'running' }, ready);
  const { unmount } = show();
  await press(whole);
  expect(await screen.findByRole('button', { name: '중지' })).toBeInTheDocument();
  unmount();
  show();
  expect(said()).toContain('만들고 있습니다');
  await waitUntil(() => expect(said()).toContain('1,502행'));
  expect(saved).toEqual([]);
  await press(whole);
  await waitUntil(() => expect(saved).toHaveLength(1));
});
