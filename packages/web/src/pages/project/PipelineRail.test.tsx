import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { PipelineRail, stationOf } from './PipelineRail';

test('each step is a station: reading, querying, checking', () => {
  expect(['', 'interpret', 'retry', 'query', 'review'].map((s) => stationOf(s as never))).toEqual([
    0, 0, 0, 1, 2,
  ]);
});

test('what it is doing is said once per step; the seconds are for the eye', () => {
  const { rerender } = render(
    <PipelineRail step="query" stage="queryspec" said="데이터를 조회하는 중" seconds={3} />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('데이터를 조회하는 중');
  expect(screen.getByRole('status')).not.toHaveTextContent('3');
  expect(screen.getByText('3초')).toHaveAttribute('aria-hidden', 'true');
  rerender(<PipelineRail step="query" stage="queryspec" said="데이터를 조회하는 중" seconds={4} />);
  expect(screen.getByRole('status')).toHaveTextContent('데이터를 조회하는 중');
});
