import { expect, test } from 'vitest';
import { lacking } from './decimal-point';

test.each<[string, (string | null)[], string[]]>([
  ['the digits each number lacks', ['3.1', '3.126', '-12', null], ['00', '', '.000', '']],
  ['nothing where all have as many', ['1,200', '35', '0'], ['', '', '']],
  ['the same of a share', ['12.5%', '3%'], ['', '.0']],
  ['a unit of its own keeps no other number from it', ['4.1억', '120.5', '7'], ['', '', '.0']],
  ['nor does a power of ten', ['9.8e-05', '0.71', '1,000'], ['', '', '.00']],
  ['words lack nothing', ['1.2.3', '2026-01', 'n/a', '-', '1,20'], ['', '', '', '', '']],
  ['nothing of no rows', [], []],
])('what the points of a column need to line up: %s', (_name, texts, needed) =>
  expect(lacking(texts)).toEqual(needed),
);
