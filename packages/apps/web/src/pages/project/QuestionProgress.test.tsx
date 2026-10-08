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

test('a step gives way to the next: the words before only drawn, never said again', () => {
  const asked = since();
  const { container, rerender } = render(
    <QuestionProgress since={asked} stage="queryspec" step="interpret" />,
  );
  rerender(<QuestionProgress since={asked} stage="queryspec" step="query" />);
  expect(screen.getByRole('status')).toHaveTextContent(/^데이터를 조회하는 중$/);
  const was = container.querySelector('.question-progress-was');
  expect(was).toHaveAttribute('aria-hidden', 'true');
  expect(was).toHaveAttribute('data-words', '질문을 읽는 중');
  expect(was).toBeEmptyDOMElement();
  expect(screen.getAllByText(/질문을 읽는 중|데이터를 조회하는 중/)).toHaveLength(1);
});

test('the stations come only once the path is known, under the words, not in a card', () => {
  const asked = since();
  const { container, rerender } = render(
    <QuestionProgress since={asked} stage="queryspec" step="interpret" />,
  );
  expect(container.querySelector('.rail')).toBeNull();
  rerender(<QuestionProgress since={asked} stage="queryspec" step="query" />);
  const rail = container.querySelector('.rail');
  expect(rail).not.toBeNull();
  // The rail says nothing of its own: the words above say it, once.
  expect(rail?.querySelector('[role="status"]')).toBeNull();
  expect(screen.getAllByRole('status')).toHaveLength(1);
});
