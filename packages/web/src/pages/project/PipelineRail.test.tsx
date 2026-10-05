import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { PipelineRail, pathKnown, reached } from './PipelineRail';

test('the path is known once a spec is read, or a later path runs; a greeting never shows one', () => {
  expect(pathKnown('', '')).toBe(false);
  expect(pathKnown('queryspec', '')).toBe(false);
  expect(pathKnown('queryspec', 'interpret')).toBe(false);
  expect(pathKnown('queryspec', 'retry')).toBe(true);
  expect(pathKnown('queryspec', 'query')).toBe(true);
  expect(pathKnown('ontop', '')).toBe(true);
  expect(pathKnown('direct', '')).toBe(true);
});

test('only the stations reached: the QuerySpec steps, or the paths passed by and the one trying', () => {
  const at = (...args: Parameters<typeof reached>) =>
    reached(...args).map((s) => `${s.key}:${s.state}`);
  expect(at('queryspec', 'query')).toEqual(['interpret:done', 'query:now']);
  expect(at('queryspec', 'review')).toEqual(['interpret:done', 'query:done', 'review:now']);
  expect(at('queryspec', 'retry')).toEqual(['interpret:done', 'retry:now']);
  expect(at('ontop', '', ['queryspec'])).toEqual(['path.queryspec:passed', 'path.ontop:now']);
  expect(at('direct', '', ['queryspec', 'ontop'])).toEqual([
    'path.queryspec:passed',
    'path.ontop:passed',
    'path.direct:now',
  ]);
  expect(at('direct', 'review', ['queryspec'])).toEqual([
    'path.queryspec:passed',
    'path.direct:done',
    'review:now',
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
