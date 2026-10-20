import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { EvaluationSummary } from '../../lib/evaluations';
import { EvaluationRunList } from './EvaluationRunList';

const run = (patch: Partial<EvaluationSummary>): EvaluationSummary => ({
  id: 'run',
  status: 'completed',
  created_at: '2026-10-20T01:00:00Z',
  base_version: 24,
  model_id: '',
  candidate_model_id: '',
  compare: false,
  cases: 47,
  completed: 47,
  passed: 40,
  failed: 5,
  unverified: 2,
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
  ...patch,
});

test('a running run shows how far it got, not its unjudged cases as unverified', () => {
  render(
    <EvaluationRunList
      runs={[
        run({ id: 'done', latency_p50_ms: 1830 }),
        run({
          id: 'live',
          status: 'running',
          created_at: '2026-10-20T03:00:00Z',
          completed: 12,
          passed: 0,
          failed: 0,
          unverified: 47,
        }),
      ]}
      current="live"
      onOpen={() => {}}
    />,
  );
  const [live, done] = screen.getAllByRole('button');
  // Newest first, and the running one is the pressed one.
  expect(live).toHaveAttribute('aria-pressed', 'true');
  expect(within(live).getByText('실행 중')).toBeInTheDocument();
  expect(within(live).getByText('12 / 47건 확인')).toBeInTheDocument();
  expect(within(live).queryByText(/미검증/)).toBeNull();
  expect(within(done).getByText('통과 40')).toBeInTheDocument();
  expect(within(done).getByText('기준 불충족 5')).toBeInTheDocument();
  expect(within(done).getByText(/p50 1,830 ms/)).toBeInTheDocument();
});

test('runs page six at a time and open on click', async () => {
  const onOpen = vi.fn();
  const runs = Array.from({ length: 10 }, (_, i) =>
    run({ id: `r${i}`, created_at: `2026-10-${String(10 + i)}T00:00:00Z` }),
  );
  render(<EvaluationRunList runs={runs} current="r9" onOpen={onOpen} />);
  const list = screen.getByRole('region', { name: '평가 기록' });
  expect(within(list).getAllByRole('listitem')).toHaveLength(6);
  await userEvent.click(screen.getByRole('button', { name: /다음/ }));
  expect(within(list).getAllByRole('listitem')).toHaveLength(4);
  await userEvent.click(within(list).getAllByRole('listitem')[3].querySelector('button')!);
  expect(onOpen).toHaveBeenCalledWith('r0');
});
