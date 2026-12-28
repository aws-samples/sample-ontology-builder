import { askedLead, askedParts } from './asked-points';

/** What each part says, a point as its number and its words. */
const read = (text: string) =>
  askedParts(text).map((part) =>
    part.kind === 'line'
      ? text.slice(part.start, part.end).trim()
      : part.points.map((point) => [
          text.slice(point.start, point.words).trim(),
          text.slice(point.words, point.end).trim(),
        ]),
  );

test('lines that begin with their number are points; what is asked before and after them is not', () => {
  const text =
    '"위험 지수"는 어떻게 계산하나요?\n1. 매장 ID: 등록 번호로 읽겠습니다.\n2. 정렬: 지수가 높은 순서로 하겠습니다.\n번호로 답해 주세요.';
  expect(read(text)).toEqual([
    '"위험 지수"는 어떻게 계산하나요?',
    [
      ['1.', '매장 ID: 등록 번호로 읽겠습니다.'],
      ['2.', '정렬: 지수가 높은 순서로 하겠습니다.'],
    ],
    '번호로 답해 주세요.',
  ]);
});

test('the parts laid end to end are the text as written', () => {
  for (const text of [
    'One line.',
    'First.\n\n1. A\n\n2. B\n   more of B\n\nLast.\n',
    '  1) a\r\n2) b',
    '\n\n1. only',
    '',
  ]) {
    const parts = askedParts(text);
    expect(parts.map((part) => text.slice(part.start, part.end)).join('')).toBe(text);
    for (const part of parts)
      if (part.kind === 'points')
        expect(part.points.map((point) => text.slice(point.start, point.end)).join('')).toBe(
          text.slice(part.start, part.end),
        );
  }
});

test('numbers in brackets inside a paragraph stay where they are', () => {
  const text =
    'Is it (1) a customer who bought twice, or (2) one who spent more? If (2), leave out (a) or (b)?';
  expect(read(text)).toEqual([text]);
});

test('a figure that begins a line is no point, nor is one out of turn', () => {
  expect(read('어느 쪽인가요?\n10. 5% 이상만 셀까요?')).toEqual([
    '어느 쪽인가요?',
    '10. 5% 이상만 셀까요?',
  ]);
  expect(read('1.5배 이상인 매장만 볼까요?')).toEqual(['1.5배 이상인 매장만 볼까요?']);
  expect(read('2026. 8. 1. 부터인가요?')).toEqual(['2026. 8. 1. 부터인가요?']);
});

test('points may go on from a number already used, in any of the ways numbers are written', () => {
  expect(read('무엇인가요?\n2. 가\n3. 나')).toEqual([
    '무엇인가요?',
    [
      ['2.', '가'],
      ['3.', '나'],
    ],
  ]);
  expect(read('(1) a\n(2) b')).toEqual([
    [
      ['(1)', 'a'],
      ['(2)', 'b'],
    ],
  ]);
  expect(read('１．店舗ID\n２．並び順')).toEqual([
    [
      ['１．', '店舗ID'],
      ['２．', '並び順'],
    ],
  ]);
  expect(read(Array.from({ length: 11 }, (_, i) => `${i + 1}. p`).join('\n'))[0]).toHaveLength(11);
});

test('a line under a point is more of that point until the next one comes', () => {
  expect(
    read('1. The table:\none row per store\n2. Sort: by revenue\n   then by name\nThanks.'),
  ).toEqual([
    [
      ['1.', 'The table:\none row per store'],
      ['2.', 'Sort: by revenue\n   then by name'],
    ],
    'Thanks.',
  ]);
});

test('what is asked before the points names the choices; a question without any is its own name', () => {
  expect(askedLead('How is it computed?\n\n1. Store ID: the key.\n2. Sort: by revenue.')).toBe(
    'How is it computed?',
  );
  expect(askedLead('Which one?')).toBe('Which one?');
  expect(askedLead('1. A\n2. B')).toBe('1. A\n2. B');
});
