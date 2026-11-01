import { cleanup, renderHook } from '@testing-library/react';
import { afterEach, expect, test } from 'vitest';
import { sending, type Question } from '../../lib/questions';
import { useArrivalNews } from './useThreadScreen';

afterEach(cleanup);

test('arrival announcements from before an access change cannot reappear after recovery', () => {
  const question: Question = { ...sending('PRIVATE OLD QUESTION', 'c'), id: 'old' };
  const initialBoundary = {};
  const deniedBoundary = {};
  const { result, rerender } = renderHook(
    ({ thread, boundary }: { thread: Question[]; boundary: object }) =>
      useArrivalNews(thread, null, boundary),
    { initialProps: { thread: [question], boundary: initialBoundary } },
  );
  rerender({ thread: [{ ...question, status: 'answered' }], boundary: initialBoundary });
  expect(result.current).toContain(question.question);
  rerender({ thread: [], boundary: deniedBoundary });
  expect(result.current).toBe('');
  rerender({
    thread: [{ ...question, status: 'answered', question: '', withheld: 'access.narrowed' }],
    boundary: deniedBoundary,
  });
  expect(result.current).toBe('');
});

test('switching conversations resets old announcements while new completions still announce', () => {
  const first = { ...sending('First question', 'first'), id: 'first' };
  const second = { ...sending('Second question', 'second'), id: 'second' };
  const { result, rerender } = renderHook(
    ({ thread, conversation }: { thread: Question[]; conversation: string }) =>
      useArrivalNews(thread, null, conversation),
    { initialProps: { thread: [first], conversation: 'first' } },
  );
  rerender({ thread: [{ ...first, status: 'answered' }], conversation: 'first' });
  expect(result.current).toContain(first.question);
  rerender({ thread: [second], conversation: 'second' });
  expect(result.current).toBe('');
  rerender({ thread: [{ ...second, status: 'answered' }], conversation: 'second' });
  expect(result.current).toContain(second.question);
  expect(result.current).not.toContain(first.question);
});
