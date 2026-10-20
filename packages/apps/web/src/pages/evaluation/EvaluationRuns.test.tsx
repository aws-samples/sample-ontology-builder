import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { EvaluationDialog } from './EvaluationDialog';

afterEach(() => vi.unstubAllGlobals());

const answer = {
  status: 'answered',
  verdict: 'passed',
  passed_by: 'answer',
  clarification: null,
  diagnostic_ref: '',
  engine: 'agent',
  message: '',
  sql: '',
  row_lower_bound: 1,
  truncated: false,
  elapsed_ms: 1,
  billed_bytes: 0,
  reference_bytes: 0,
  turns: 1,
  error: '',
  result_digest: '',
  evidence_mode: 'base',
  answer_path: 'agent',
  documents: [],
  columns: [],
  rows: [],
  checks: [],
};
const summary = (id: string, day: string) => ({
  id,
  status: 'completed',
  created_at: `2026-10-${day}T00:00:00Z`,
  base_version: 24,
  model_id: '',
  candidate_model_id: '',
  compare: false,
  cases: 1,
  completed: 1,
  passed: 1,
  failed: 0,
  unverified: 0,
  improved: 0,
  regressed: 0,
  changed: 0,
  intended: 0,
  needs_acknowledgement: 0,
  billed_bytes: 0,
  max_scan_bytes: 0,
  unknown_bytes: 0,
  cancel_requested: false,
  revision: 1,
  error: '',
});

test('switching runs shows a loading state, never the last run’s results as the new one’s', async () => {
  const runs = [summary('new', '20'), summary('old', '10')];
  let releaseOld!: () => void;
  const oldReady = new Promise<void>((resolve) => {
    releaseOld = resolve;
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (url.endsWith('/evaluations/runs')) return Response.json({ runs });
      const run = url.match(/\/runs\/(\w+)/)?.[1];
      if (run) {
        if (run === 'old') await oldReady;
        const s = runs.find((r) => r.id === run)!;
        return Response.json({
          ...s,
          summary: s,
          cases: [{ id: `case-${run}`, title: `${run} 질문`, question: `${run} 질문` }],
          results: [{ case_id: `case-${run}`, title: `${run} 질문`, revision: 1, before: answer }],
          today: '2026-10-20',
          matched: 1,
        });
      }
      if (url.includes('/evaluations/cases')) return Response.json({ cases: [], total: 0 });
      return Response.json({ models: [] });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EvaluationDialog projectId="p" canEdit open onClose={() => {}} />
    </QueryClientProvider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: '평가 실행' }));
  // The newest run opens by itself.
  expect(await screen.findByRole('heading', { name: /new 질문/ })).toBeInTheDocument();
  const list = screen.getByRole('region', { name: '평가 기록' });
  await userEvent.click(within(list).getAllByRole('button')[1]);
  expect(await screen.findByRole('status', { name: '결과' })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: /new 질문/ })).toBeNull();
  releaseOld();
  expect(await screen.findByRole('heading', { name: /old 질문/ })).toBeInTheDocument();
  expect(screen.queryByRole('status', { name: '결과' })).toBeNull();
});
