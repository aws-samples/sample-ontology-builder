import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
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
