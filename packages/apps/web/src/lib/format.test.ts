import i18n from '../i18n';
import { compactKo, fullKo, sinceWhen, toNumber } from './format';

test('large numbers read in Korean units', () => {
  expect(compactKo(24799765699)).toBe('248억');
  expect(compactKo(3156594562)).toBe('31.6억');
  expect(compactKo(492927578)).toBe('4.93억');
  expect(compactKo(1015797)).toBe('102만');
  expect(compactKo(9300)).toBe('9,300');
  expect(compactKo(422489.99)).toBe('42.2만');
});

test('a short number of four digits is separated, in each language that has one', async () => {
  const said = async (language: string) => {
    await i18n.changeLanguage(language);
    return [87_500_000, -12_345_678, 1_015_797, 99_999_999_999, 184_200_000].map((n) =>
      compactKo(n),
    );
  };
  // Three significant digits and the unit stay as they were.
  expect(await said('ja')).toEqual(['8,750万', '-1,230万', '102万', '1,000億', '1.84億']);
  expect(await said('en')).toEqual(['87.5M', '-12.3M', '1.02M', '100B', '184M']);
  expect(await said('ko')).toEqual(['8,750만', '-1,230만', '102만', '1,000억', '1.84억']);
});

test('scientific strings from Athena are numbers', () => {
  expect(toNumber('2.4799765699E10')).toBe(24799765699);
  expect(toNumber('KR')).toBeNull();
  expect(fullKo(24799765699)).toBe('24,799,765,699');
});

test('a small fraction is never shown as 0: significant digits below 1', () => {
  expect(compactKo(0.0457)).toBe('0.0457');
  expect(compactKo(0.004)).toBe('0.004');
  expect(compactKo(-0.00123456)).toBe('-0.00123');
  expect(fullKo(0.0457123456)).toBe('0.0457123456');
  expect(compactKo(1.25)).toBe('1.25');
  expect(compactKo(0)).toBe('0');
});

test('a zero reads 0, never -0, and a value below zero keeps its sign', () => {
  // Athena keeps the sign of a DOUBLE's zero: a median of -0.0 alone comes back "-0.0".
  const zero = toNumber('-0.0')!;
  expect(Object.is(zero, -0)).toBe(true);
  expect(compactKo(zero)).toBe('0');
  expect(fullKo(zero)).toBe('0');
  expect(compactKo(zero, 'percent')).toBe('0%');
  expect(fullKo(zero, 'percent')).toBe('0%');
  expect(compactKo(-0.00123456)).toBe('-0.00123');
  expect(compactKo(-1.004)).toBe('-1');
  expect(compactKo(-12345678)).toBe('-1,230만');
  expect(fullKo(-1234.4)).toBe('-1,234.4');
});

test('a share reads as a percentage, with the precision its size needs', () => {
  expect(compactKo(0.0457, 'percent')).toBe('4.57%');
  expect(compactKo(0.4567, 'percent')).toBe('45.7%');
  expect(compactKo(0.0003, 'percent')).toBe('0.03%');
  expect(compactKo(1, 'percent')).toBe('100%');
  expect(compactKo(12.345, 'percent')).toBe('1,235%');
  expect(fullKo(0.045712345, 'percent')).toBe('4.57123%');
});

test('how long ago reads in the reader language, in the nearest whole unit', () => {
  const now = Date.parse('2026-10-01T12:00:00Z');
  expect(sinceWhen('2026-10-01T11:59:00Z', 'ko', now)).toBe('1분 전');
  expect(sinceWhen('2026-10-01T11:58:00Z', 'ko', now)).toBe('2분 전');
  expect(sinceWhen('2026-10-01T09:00:00Z', 'en', now)).toBe('3 hours ago');
  expect(sinceWhen('2026-09-30T12:00:00Z', 'ko', now)).toBe('어제');
  expect(sinceWhen('2026-08-01T12:00:00Z', 'ja', now)).toBe('2 か月前');
  expect(sinceWhen('2024-10-01T12:00:00Z', 'en', now)).toBe('2 years ago');
});

test.each([
  ['ko', '방금'],
  ['en', 'just now'],
  ['ja', 'たった今'],
])('in %s, under a minute ago is "%s", by a clock a little ahead too', async (lang, word) => {
  await i18n.changeLanguage(lang);
  try {
    const now = Date.parse('2026-10-01T12:00:00Z');
    for (const moment of ['11:59:01', '12:00:00', '12:00:20'])
      expect(sinceWhen(`2026-10-01T${moment}Z`, lang, now)).toBe(word);
  } finally {
    await i18n.changeLanguage('ko');
  }
});
