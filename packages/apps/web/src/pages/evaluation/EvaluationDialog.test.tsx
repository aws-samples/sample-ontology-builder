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
  await userEvent.click(screen.getByRole('button', { name: '기준 질문 등록' }));
  await userEvent.type(screen.getByLabelText('제목'), '결제 사용자 확인');
  await userEvent.type(screen.getByLabelText('질문'), '결제 사용자는 몇 명인가요?');
  await userEvent.click(screen.getByRole('button', { name: '검사 추가' }));
  const checks = screen.getAllByRole('group');
  const added = within(checks[1]);
  await userEvent.selectOptions(added.getByLabelText('검사 종류'), 'sql_result');
  await userEvent.type(
    added.getByLabelText('기대 내용 또는 기준 SQL'),
    'SELECT count(*) FROM shop.sales',
  );
  await userEvent.click(screen.getByRole('button', { name: '저장' }));
  expect(await screen.findByText('결제 사용자 확인')).toBeInTheDocument();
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
  expect(await screen.findByText(/기준 질문이 없습니다/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '기준 질문 등록' })).toBeNull();
  expect(screen.queryByRole('button', { name: '선택한 질문 평가' })).toBeNull();
});
