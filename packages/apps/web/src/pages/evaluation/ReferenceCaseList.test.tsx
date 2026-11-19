import { render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReferenceCase } from '../../lib/evaluations';
import { ReferenceCaseList } from './ReferenceCaseList';

const kept = {
  id: 'c1',
  project_id: 'p',
  revision: 1,
  title: '전체 건수',
  question: '전체 건수',
  suite: 'default',
  checks: [
    { kind: 'status', value: 'answered', required: true },
    {
      kind: 'number',
      value: '',
      column: '',
      minimum: 1250,
      maximum: 1250,
      tolerance: 0.125,
      required: true,
    },
  ],
  as_of: '2026-11-20',
  origin_question: 'q1',
  reference_source: 'existing_answer',
  observed_outcome: 'correct',
  archived: false,
} as unknown as ReferenceCase;

test('a case kept from a confirmed answer says so, its expected value and day, and a lost pair', () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ReferenceCaseList
        projectId="p"
        items={[kept]}
        canEdit={false}
        selected={new Set()}
        onPick={vi.fn()}
        onEdit={vi.fn()}
        onArchive={vi.fn()}
        busy={false}
        unpaired={new Set(['c1'])}
      />
    </QueryClientProvider>,
  );
  expect(screen.getByText(/확인한 답에서 저장/)).toHaveTextContent('기준일 2026-11-20');
  expect(screen.getByText('… = 1250 ± 0.125')).toBeInTheDocument();
  expect(screen.getByText('짝이 없습니다: 확인한 답의 예시가 지워졌습니다')).toBeInTheDocument();
});
