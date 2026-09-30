import { renderHook } from '@testing-library/react';
import { expect, test } from 'vitest';
import { grownKey, useGrownOnce } from './grown-once';

test('a graph grows in once: drawn again with the same nodes it is already grown, with new ones it grows again', () => {
  const key = grownKey(['c:user', 't:db.orders']);
  const first = renderHook(({ k }) => useGrownOnce(k), { initialProps: { k: key } });
  expect(first.result.current).toBe(false);
  // The same graph drawn again (a window opened again, the deck read again).
  expect(renderHook(() => useGrownOnce(key)).result.current).toBe(true);
  // What it holds has changed: it grows in again, showing what is new.
  first.rerender({ k: grownKey(['c:user', 't:db.orders', 'w:VIP']) });
  expect(first.result.current).toBe(false);
});
