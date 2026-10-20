import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { EvaluationDialog } from './EvaluationDialog';
import { waitUntil } from '../../test-wait';

afterEach(() => vi.unstubAllGlobals());

test('a reference is registered and evaluated against the frozen draft and case revision', async () => {
  const saved: Record<string, unknown>[] = [];
  const starts: Record<string, unknown>[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/question-options'))
        return Response.json({ models: [], default_model: 'default' });
      if (url.endsWith('/evaluations/cases')) {
        if (init?.method === 'POST') {
          const item = { ...JSON.parse(String(init.body)), id: 'case-1', revision: 1 };
          saved.push(item);
          return Response.json(item);
        }
        return Response.json({ cases: saved });
      }
      if (url.endsWith('/evaluations/runs')) {
        if (init?.method === 'POST') {
          starts.push(JSON.parse(String(init.body)));
          return Response.json({ id: 'run-1', status: 'queued' });
        }
        return Response.json({ runs: [] });
      }
      if (url.endsWith('/runs/run-1'))
        return Response.json({
          id: 'run-1',
          status: 'completed',
          base_version: 7,
          cases: saved,
          results: [],
          today: '2026-08-01',
          compare: true,
        });
      throw new Error(`unexpected ${url}`);
    }),
  );
  const draft = [{ kind: 'table.update' as const, table: 'shop.sales', label: '결제' }];
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EvaluationDialog
        projectId="p"
        snapshot={{ version: 7 } as KnowledgeSnapshot}
        canEdit
        open
        changes={draft}
        onClose={() => {}}
      />
    </QueryClientProvider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: '첫 기준 질문 등록' }));
  await userEvent.type(screen.getByLabelText('질문'), '결제 사용자는 몇 명인가요?');
  await userEvent.click(screen.getByRole('button', { name: '기준 추가' }));
  await userEvent.click(
    within(screen.getByRole('group', { name: '함께 확인할 항목을 선택하세요.' })).getByRole(
      'button',
      { name: '정답 SQL 결과' },
    ),
  );
  const added = within(screen.getByRole('group', { name: '기준 2' }));
  await userEvent.type(
    added.getByLabelText('정답으로 비교할 SQL'),
    'SELECT count(*) FROM shop.sales',
  );
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  expect(await screen.findByText('결제 사용자는 몇 명인가요?')).toBeInTheDocument();
  expect(saved[0].title).toBe('결제 사용자는 몇 명인가요?');
  expect(saved[0].checks).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ kind: 'sql_result', value: 'SELECT count(*) FROM shop.sales' }),
    ]),
  );
  await userEvent.click(screen.getByRole('button', { name: '선택한 질문 평가' }));
  await waitUntil(() => expect(starts).toHaveLength(1));
  expect(starts[0]).toMatchObject({
    case_ids: ['case-1'],
    case_revisions: { 'case-1': 1 },
    changes: draft,
    base_version: 7,
  });
  expect(await screen.findByText('완료')).toBeInTheDocument();
});

test('a viewer can read reference questions but cannot register or start one', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      Response.json(
        url.endsWith('/cases')
          ? { cases: [] }
          : url.endsWith('/runs')
            ? { runs: [] }
            : { models: [] },
      ),
    ),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EvaluationDialog projectId="p" canEdit={false} open onClose={() => {}} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('첫 기준 질문을 남겨 보세요')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '기준 질문 등록' })).toBeNull();
  expect(screen.queryByRole('button', { name: '선택한 질문 평가' })).toBeNull();
});

test('the case search keeps its box focused and whole while the list reloads', async () => {
  const searched: string[] = [];
  const reference = (id: string, title: string) => ({
    id,
    revision: 1,
    title,
    question: title,
    suite: 'default',
    archived: false,
    checks: [{ kind: 'semantic', value: '채널별 수' }],
  });
  const all = [reference('a', '결제 사용자 수'), reference('b', '가입 채널 비중')];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (url.includes('/evaluations/cases')) {
        const words = new URL(url, 'http://x').searchParams.get('words') ?? '';
        searched.push(words);
        // Slower than typing, so a keystroke lands while the list is loading.
        await new Promise((r) => setTimeout(r, 50));
        return Response.json({ cases: all.filter((c) => c.title.includes(words)), total: 2 });
      }
      if (url.endsWith('/evaluations/runs')) return Response.json({ runs: [] });
      return Response.json({ models: [] });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EvaluationDialog projectId="p" canEdit open onClose={() => {}} />
    </QueryClientProvider>,
  );
  const box = await screen.findByRole('searchbox', { name: '질문·묶음 검색' });
  await userEvent.type(box, '결제 사용', { delay: 40 });
  expect(screen.getByRole('searchbox', { name: '질문·묶음 검색' })).toBe(box);
  expect(box).toHaveFocus();
  expect(box).toHaveValue('결제 사용');
  await waitUntil(() => expect(searched.at(-1)).toBe('결제 사용'));
  await waitUntil(() => expect(screen.queryByText('가입 채널 비중')).toBeNull());
  expect(screen.getByText('결제 사용자 수')).toBeInTheDocument();
  expect(box).toHaveFocus();
  // Typing is debounced: not one request per keystroke.
  expect(searched.filter((w) => w && w !== '결제 사용').length).toBeLessThan(5);
});
