import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { ReferenceEditor } from './ReferenceEditor';
import { newCheck } from './reference-form';
import { waitUntil } from '../../test-wait';

afterEach(() => vi.unstubAllGlobals());
const show = (seed = {}) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ReferenceEditor projectId="p" seed={seed} onSaved={() => {}} onCancel={() => {}} />
    </QueryClientProvider>,
  );

test('switching the primary expectation preserves entered content and sends the selected criterion', async () => {
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      bodies.push(body);
      return Response.json({ ...body, id: 'case', revision: 1 });
    }),
  );
  show();
  await userEvent.type(screen.getByLabelText('질문'), '월별 결제 사용자는?');
  await userEvent.click(screen.getByRole('button', { name: /^답변 내용/ }));
  await userEvent.type(
    screen.getByLabelText('답변이 만족해야 할 내용'),
    '사용자를 중복 없이 세어야 합니다.',
  );
  await userEvent.click(screen.getByRole('button', { name: /^SQL 결과/ }));
  await userEvent.type(
    screen.getByLabelText('정답으로 비교할 SQL'),
    'SELECT count(*) FROM shop.sales',
  );
  await userEvent.click(screen.getByRole('button', { name: /^답변 내용/ }));
  expect(screen.getByLabelText('답변이 만족해야 할 내용')).toHaveValue(
    '사용자를 중복 없이 세어야 합니다.',
  );
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitUntil(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({
    title: '월별 결제 사용자는?',
    checks: [
      expect.objectContaining({ kind: 'rubric', value: '사용자를 중복 없이 세어야 합니다.' }),
    ],
  });
});

test('an edited range and date are kept without expanding every advanced field', async () => {
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      bodies.push(body);
      return Response.json({ ...body, id: 'case', revision: 1 });
    }),
  );
  show({
    question: '활성 사용자는?',
    title: '주간 활성',
    as_of: '2026-08-01',
    checks: [
      { ...newCheck('number'), minimum: 100, maximum: 120, tolerance: 0.5, column: 'users' },
    ],
  });
  expect(screen.getByLabelText('최솟값')).toHaveValue(100);
  expect(screen.getByLabelText('최댓값')).toHaveValue(120);
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitUntil(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({
    title: '주간 활성',
    as_of: '2026-08-01',
    checks: [
      expect.objectContaining({ minimum: 100, maximum: 120, tolerance: 0.5, column: 'users' }),
    ],
  });
});

test('a status-only reference asks for content or a result before saving', async () => {
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  show({ question: '활성 사용자는?' });
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  expect(
    screen.getByText(
      '답변 상태나 응답 시간만으로 정답을 확인할 수 없습니다. 기대하는 내용이나 결과를 필수 기준으로 추가해 주세요.',
    ),
  ).toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
  expect(screen.getByRole('group', { name: '함께 확인할 항목을 선택하세요.' })).toBeVisible();
});

test('choosing a criterion closes its dialog, focuses the value and keeps a readable summary', async () => {
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      bodies.push(body);
      return Response.json({ ...body, id: 'case', revision: 1 });
    }),
  );
  show({
    question: '지난달 오류 건수는?',
    checks: [{ ...newCheck('number'), minimum: 12, maximum: 12 }],
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: '기준 추가' }));
  const picker = screen.getByRole('dialog', { name: '기준 추가' });
  expect(picker).toHaveAttribute('open');
  await user.click(within(picker).getByRole('button', { name: '응답 시간' }));
  await waitUntil(() => expect(screen.getByLabelText('최대 응답 시간')).toHaveFocus());
  expect(picker).not.toHaveAttribute('open');
  expect(screen.getByRole('button', { name: '응답 시간 상한 추가' })).toBeDisabled();
  await user.click(screen.getByRole('button', { name: '10초' }));
  expect(screen.getByLabelText('최대 응답 시간')).toHaveValue(10);
  await user.click(screen.getByRole('button', { name: '응답 시간 설정' }));
  expect(screen.getByText('10초 이하')).toBeVisible();
  expect(screen.getByText('2개 중 2개 입력 완료')).toBeVisible();
  await user.click(screen.getByRole('button', { name: '저장' }));
  await waitUntil(() => expect(bodies).toHaveLength(1));
  expect(bodies[0].checks).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ kind: 'latency', minimum: null, maximum: 10000 }),
    ]),
  );
});

test('readable performance units save milliseconds and bytes without losing lower bounds or tolerance', async () => {
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      bodies.push(body);
      return Response.json({ ...body, id: 'case', revision: 1 });
    }),
  );
  show({
    question: '활성 사용자는?',
    checks: [
      { ...newCheck('number'), minimum: 100, maximum: 120 },
      { ...newCheck('latency'), minimum: 250, maximum: 2500, tolerance: 50 },
      { ...newCheck('scan_bytes'), minimum: 4096, maximum: 1024 ** 3, tolerance: 1024 },
    ],
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: '응답 시간 설정' }));
  expect(screen.getByLabelText('최솟값')).toHaveValue(0.25);
  const latency = screen.getByLabelText('최대 응답 시간');
  await user.clear(latency);
  await user.type(latency, '4.25');
  await user.selectOptions(screen.getByLabelText('최대 응답 시간 단위'), '1');
  expect(latency).toHaveValue(4250);
  expect(screen.getByLabelText('최솟값')).toHaveValue(250);
  await user.click(screen.getByRole('button', { name: '스캔량 설정' }));
  expect(screen.getByLabelText('최대 스캔량')).toHaveValue(1);
  await user.selectOptions(screen.getByLabelText('최대 스캔량 단위'), String(1024 ** 2));
  expect(screen.getByLabelText('최대 스캔량')).toHaveValue(1024);
  await user.click(screen.getByRole('button', { name: '100 MiB' }));
  await user.click(screen.getByRole('button', { name: '저장' }));
  await waitUntil(() => expect(bodies).toHaveLength(1));
  expect(bodies[0].checks).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ kind: 'latency', minimum: 250, maximum: 4250, tolerance: 50 }),
      expect.objectContaining({
        kind: 'scan_bytes',
        minimum: 4096,
        maximum: 100 * 1024 ** 2,
        tolerance: 1024,
      }),
    ]),
  );
});

test('saving opens and focuses an unfinished collapsed criterion', async () => {
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  show({
    question: '활성 사용자는?',
    checks: [{ ...newCheck('number'), minimum: 100, maximum: 120 }, newCheck('latency')],
  });
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitUntil(() => expect(screen.getByLabelText('최대 응답 시간')).toHaveFocus());
  expect(screen.getByRole('alert')).toHaveTextContent('응답 시간의 기준을 입력해 주세요.');
  expect(fetch).not.toHaveBeenCalled();
});

test('closing and reopening restores only this question’s draft, and explicit discard resets it', async () => {
  const client = new QueryClient();
  const editor = (open: boolean, id = 'q1') => (
    <QueryClientProvider client={client}>
      {open && (
        <ReferenceEditor
          key={id}
          projectId="p"
          draftId={id}
          seed={{ question: '원래 질문' }}
          onCancel={() => {}}
        />
      )}
    </QueryClientProvider>
  );
  const { rerender } = render(editor(true));
  await userEvent.type(screen.getByLabelText('질문'), ' 추가 조건');
  rerender(editor(false));
  rerender(editor(true));
  expect(screen.getByLabelText('질문')).toHaveValue('원래 질문 추가 조건');
  rerender(editor(true, 'q2'));
  expect(screen.getByLabelText('질문')).toHaveValue('원래 질문');
  rerender(editor(true));
  expect(screen.getByLabelText('질문')).toHaveValue('원래 질문 추가 조건');
  await userEvent.click(screen.getByRole('button', { name: '작성 내용 버리기' }));
  rerender(editor(false));
  rerender(editor(true));
  expect(screen.getByLabelText('질문')).toHaveValue('원래 질문');
});

test('accepted ask-backs are typed as comma-separated words and saved as a list', async () => {
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      bodies.push(body);
      return Response.json({ ...body, id: 'case', revision: 1 });
    }),
  );
  show({ checks: [{ ...newCheck('rubric'), value: '지역별 매출을 설명한다.' }] });
  await userEvent.type(screen.getByLabelText('질문'), '매출은?');
  const accepts = screen.getByLabelText(/^받아들일 되묻기/);
  await userEvent.type(accepts, '지역, 최근 기간,');
  expect(accepts).toHaveValue('지역, 최근 기간,');
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  await waitUntil(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({ accepts_clarification: ['지역', '최근 기간'] });
});
