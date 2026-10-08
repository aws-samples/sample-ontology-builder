import { act, renderHook } from '@testing-library/react';
import { expect, test } from 'vitest';
import { setAnswerTrace, useAnswerTrace } from './answer-trace';

test('what an answer was counted from is read where it is lit, and the same tables again change nothing', () => {
  let renders = 0;
  const { result } = renderHook(() => {
    renders++;
    return useAnswerTrace();
  });
  act(() => setAnswerTrace(new Set(['a.t1', 'a.t2'])));
  expect([...result.current!]).toEqual(['a.t1', 'a.t2']);
  const drawn = renders;
  act(() => setAnswerTrace(new Set(['a.t2', 'a.t1'])));
  expect(renders).toBe(drawn);
  act(() => setAnswerTrace(null));
  expect(result.current).toBeNull();
});
