import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { QuestionProgress } from './QuestionProgress';

test('the same Knoria thinking indicator remains while query stages change', () => {
  const since = new Date().toISOString();
  const { container, rerender } = render(
    <QuestionProgress since={since} stage="queryspec" step="interpret" />,
  );
  const status = screen.getByRole('status', { name: '생각 중' });
  const mark = status.querySelector('img');
  expect(mark).toHaveAttribute('src', '/brand-mark.svg');
  for (const step of ['query', 'review', 'retry'] as const) {
    rerender(<QuestionProgress since={since} stage="queryspec" step={step} />);
    expect(screen.getByRole('status', { name: '생각 중' })).toBe(status);
    expect(status.querySelector('img')).toBe(mark);
  }
  expect(container.querySelector('.progress-chips')).toBeNull();
});

test('a given label is both the accessible status and the visible activity', () => {
  render(
    <QuestionProgress since={new Date().toISOString()} label="선택한 기준으로 다시 확인합니다" />,
  );
  expect(screen.getByRole('status', { name: '선택한 기준으로 다시 확인합니다' }).textContent).toBe(
    '선택한 기준으로 다시 확인합니다…',
  );
});
