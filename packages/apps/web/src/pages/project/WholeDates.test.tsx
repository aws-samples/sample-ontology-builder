import { render } from '@testing-library/react';
import { expect, test } from 'vitest';
import { WholeDates } from './WholeDates';

/** The words as they stand, and which of them stay on one line. */
function drawn(text: string) {
  const { container } = render(<WholeDates text={text} />);
  return {
    text: container.textContent,
    whole: [...container.querySelectorAll('span')].map((node) => {
      expect(node).toHaveStyle({ whiteSpace: 'nowrap' });
      return node.textContent;
    }),
  };
}

test.each([
  [
    '데이터가 2026-08-29까지만 있어 2026-08-01~2026-08-29의 값입니다.',
    ['2026-08-29', '2026-08-01', '2026-08-29'],
  ],
  ['Data ends on 2026-08-29.', ['2026-08-29']],
  ['2026-08と2026-07を比べます。', ['2026-08', '2026-07']],
  ['2026-08-29 09:30:00', ['2026-08-29']],
])('the dates in “%s” stay whole, and its words as written', (text, dates) => {
  expect(drawn(text)).toEqual({ text, whole: dates });
});

test.each(['매장 1184-20', '010-2026-08291', 'SKU12026-08-29', ''])(
  '“%s” has no date, and is left as it is',
  (text) => {
    expect(drawn(text)).toEqual({ text, whole: [] });
  },
);
