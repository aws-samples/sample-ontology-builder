import { compactKo, fullKo, toNumber } from './format';

test('large numbers read in Korean units', () => {
  expect(compactKo(24799765699)).toBe('248억');
  expect(compactKo(3156594562)).toBe('31.6억');
  expect(compactKo(492927578)).toBe('4.93억');
  expect(compactKo(1015797)).toBe('102만');
  expect(compactKo(9300)).toBe('9,300');
  expect(compactKo(422489.99)).toBe('42.2만');
});

test('scientific strings from Athena are numbers', () => {
  expect(toNumber('2.4799765699E10')).toBe(24799765699);
  expect(toNumber('KR')).toBeNull();
  expect(fullKo(24799765699)).toBe('24,799,765,699');
});
