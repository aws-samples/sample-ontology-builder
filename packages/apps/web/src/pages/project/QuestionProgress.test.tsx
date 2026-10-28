import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { QuestionProgress } from './QuestionProgress';

const since = () => new Date(Date.now() - 3000).toISOString();
const chips = (container: HTMLElement) =>
  [...container.querySelectorAll('.progress-chips > .progress-chip-step')] as HTMLElement[];

test('what it is doing is said once per step; the seconds are for the eye', () => {
  const asked = since();
  const { container, rerender } = render(
    <QuestionProgress since={asked} stage="queryspec" step="query" />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('데이터를 조회하는 중');
  expect(screen.getByRole('status')).not.toHaveTextContent('3');
  expect(container.querySelector('[data-current]')).toHaveTextContent('조회 중…');
  rerender(<QuestionProgress since={asked} stage="queryspec" step="query" />);
  expect(screen.getByRole('status')).toHaveTextContent('데이터를 조회하는 중');
});

test('new steps append to the one row of chips, never a vertical rail', () => {
  const asked = since();
  const { container, rerender } = render(
    <QuestionProgress since={asked} stage="queryspec" step="interpret" />,
  );
  expect(chips(container)[0]).toHaveTextContent('해석 중…');
  rerender(<QuestionProgress since={asked} stage="queryspec" step="query" />);
  expect(screen.getByRole('status')).toHaveTextContent(/^데이터를 조회하는 중$/);
  expect(chips(container)).toHaveLength(2);
  const [first] = chips(container);
  expect(first).toHaveTextContent(/^해석$/);
  expect(first.querySelector('.progress-chip')).toHaveAttribute('data-state', 'done');
  expect(container.querySelector('.question-progress-steps')).toBeNull();
});

test('the path is not named before it is known and there is one live status', () => {
  const asked = since();
  const { container, rerender } = render(
    <QuestionProgress since={asked} stage="queryspec" step="interpret" />,
  );
  expect(screen.queryByText('QuerySpec')).not.toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('질문을 읽는 중');
  expect(chips(container)).toHaveLength(1);
  rerender(<QuestionProgress since={asked} stage="queryspec" step="query" />);
  expect(screen.getAllByRole('status')).toHaveLength(1);
});

test('retry and fallback keep the earlier steps and a new question starts fresh', () => {
  const asked = since();
  const { container, rerender } = render(
    <QuestionProgress since={asked} stage="queryspec" step="retry" />,
  );
  expect(chips(container)).toHaveLength(2);
  rerender(<QuestionProgress since={asked} stage="ontop" tried={['queryspec']} />);
  const kept = chips(container);
  expect(kept).toHaveLength(3);
  expect(kept[1].querySelector('.progress-chip')).toHaveAttribute('data-state', 'passed');
  expect(screen.getByRole('status')).toHaveTextContent('Ontop');
  rerender(<QuestionProgress since={asked} stage="direct" tried={['queryspec', 'ontop']} />);
  // Three done chips and the current one fit before the fold.
  expect(chips(container)).toHaveLength(4);
  rerender(<QuestionProgress since="2026-10-11T00:00:00Z" stage="queryspec" step="interpret" />);
  expect(chips(container)).toHaveLength(1);
  expect(screen.queryByText('Ontop')).not.toBeInTheDocument();
});
