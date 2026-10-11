import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { QuestionProgress } from './QuestionProgress';

const since = () => new Date(Date.now() - 3000).toISOString();

test('what it is doing is said once per step; the seconds and the mark are for the eye', () => {
  const asked = since();
  const { container, rerender } = render(
    <QuestionProgress since={asked} stage="queryspec" step="query" />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('데이터를 조회하는 중');
  expect(screen.getByRole('status')).not.toHaveTextContent('3');
  expect(screen.getByText('3초')).toHaveAttribute('aria-hidden', 'true');
  expect(container.querySelector('svg.loader-mark')).toHaveAttribute('aria-hidden', 'true');
  rerender(<QuestionProgress since={asked} stage="queryspec" step="query" />);
  expect(screen.getByRole('status')).toHaveTextContent('데이터를 조회하는 중');
});

test('new steps append below the existing steps without replacing the header', () => {
  const asked = since();
  const { container, rerender } = render(
    <QuestionProgress since={asked} stage="queryspec" step="interpret" />,
  );
  const first = screen.getByRole('listitem');
  rerender(<QuestionProgress since={asked} stage="queryspec" step="query" />);
  expect(screen.getByRole('status')).toHaveTextContent(/^데이터를 조회하는 중$/);
  expect(screen.getAllByRole('listitem')).toHaveLength(2);
  expect(screen.getAllByRole('listitem')[0]).toBe(first);
  expect(first).toHaveAttribute('data-state', 'done');
  expect(container.querySelector('.question-progress-was')).toBeNull();
  expect(screen.getByText('답변을 준비하고 있습니다')).toBeInTheDocument();
});

test('the path is named only when known and the timeline has one live status', () => {
  const asked = since();
  const { container, rerender } = render(
    <QuestionProgress since={asked} stage="queryspec" step="interpret" />,
  );
  expect(container.querySelector('.rail')).toBeNull();
  expect(screen.queryByText('QuerySpec')).not.toBeInTheDocument();
  expect(screen.getAllByRole('listitem')).toHaveLength(1);
  rerender(<QuestionProgress since={asked} stage="queryspec" step="query" />);
  expect(container.querySelector('.question-progress-steps')).not.toBeNull();
  expect(screen.getAllByRole('status')).toHaveLength(1);
});

test('retry and fallback keep the earlier steps and a new question starts fresh', () => {
  const asked = since();
  const { rerender } = render(<QuestionProgress since={asked} stage="queryspec" step="retry" />);
  const earlier = screen.getAllByRole('listitem');
  rerender(<QuestionProgress since={asked} stage="ontop" tried={['queryspec']} />);
  expect(screen.getAllByRole('listitem')).toHaveLength(3);
  expect(screen.getAllByRole('listitem')[0]).toBe(earlier[0]);
  expect(screen.getAllByRole('listitem')[1]).toBe(earlier[1]);
  expect(earlier[1]).toHaveAttribute('data-state', 'passed');
  expect(screen.getByRole('status')).toHaveTextContent('Ontop');
  rerender(<QuestionProgress since={asked} stage="direct" tried={['queryspec', 'ontop']} />);
  expect(screen.getAllByRole('listitem')).toHaveLength(4);
  rerender(<QuestionProgress since="2026-10-11T00:00:00Z" stage="queryspec" step="interpret" />);
  expect(screen.getAllByRole('listitem')).toHaveLength(1);
  expect(screen.queryByText('Ontop')).not.toBeInTheDocument();
});
