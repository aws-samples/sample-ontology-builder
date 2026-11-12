import { expect, test } from 'vitest';
import { proseRepeats } from './reason-in-prose';

const reason = '2023년 6월에 접수된 결제를 매장 ID별로 셌습니다.';

test('the exact sentence inside the prose is a repeat', () => {
  expect(proseRepeats(`${reason} 매장 1은 2,311건입니다.`, reason)).toBe(true);
});

test('the same sentence through Markdown, spacing or a missing stop is a repeat', () => {
  expect(proseRepeats('2023년 6월에 **접수된 결제**를  매장 ID별로 셌습니다', reason)).toBe(true);
  expect(proseRepeats('결과: 2023년 6월에 접수된 결제를\n매장 ID별로 셌습니다. 끝.', reason)).toBe(
    true,
  );
});

test('a paraphrase, a part of the sentence or no prose is not a repeat', () => {
  expect(proseRepeats('6월 결제를 매장마다 셌습니다.', reason)).toBe(false);
  expect(proseRepeats('2023년 6월에 접수된 결제', reason)).toBe(false);
  expect(proseRepeats('', reason)).toBe(false);
  expect(proseRepeats(undefined, reason)).toBe(false);
  expect(proseRepeats('anything', '  ')).toBe(false);
});
