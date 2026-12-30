import { afterAll, describe, expect, test } from 'vitest';
import i18n from '../i18n';
import { besidePeriod, conditionWords, periodOf } from './condition-words';

afterAll(async () => {
  await i18n.changeLanguage('ko');
});

describe('a condition is said as a person says it', () => {
  const cases: [string, unknown[]][] = [
    ['=', ['성수']],
    ['<>', ['취소']],
    ['!=', ['취소']],
    ['>=', ['10']],
    ['<=', ['2026-08-31 00:00:00']],
    ['<', ['3']],
    ['between', ['2026-08-01 00:00:00', '2026-08-31']],
    ['in', ['성수', '전주']],
    ['in', ['성수']],
    ['not in', ['성수', '전주']],
    ['is null', []],
    ['IS NOT NULL', []],
    ['like', ['%본점%']],
  ];
  test.each([
    [
      'ko',
      [
        '매장 = 성수',
        '매장 ≠ 취소',
        '매장 ≠ 취소',
        '매장 ≥ 10',
        '매장 ≤ 2026-08-31',
        '매장 < 3',
        '매장: 2026-08-01 ~ 2026-08-31',
        '매장: 성수, 전주 중 하나',
        '매장 = 성수',
        '매장: 성수, 전주 제외',
        '매장: 값 없음',
        '매장: 값 있음',
        "매장: '본점' 포함",
      ],
    ],
    [
      'en',
      [
        '매장 = 성수',
        '매장 ≠ 취소',
        '매장 ≠ 취소',
        '매장 ≥ 10',
        '매장 ≤ 2026-08-31',
        '매장 < 3',
        '매장: 2026-08-01 ~ 2026-08-31',
        '매장: one of 성수, 전주',
        '매장 = 성수',
        '매장: none of 성수, 전주',
        '매장: no value',
        '매장: has a value',
        "매장: contains '본점'",
      ],
    ],
    [
      'ja',
      [
        '매장 = 성수',
        '매장 ≠ 취소',
        '매장 ≠ 취소',
        '매장 ≥ 10',
        '매장 ≤ 2026-08-31',
        '매장 < 3',
        '매장: 2026-08-01 ~ 2026-08-31',
        '매장: 성수, 전주のいずれか',
        '매장 = 성수',
        '매장: 성수, 전주を除く',
        '매장: 値なし',
        '매장: 値あり',
        '매장: 「본점」を含む',
      ],
    ],
  ])('in %s', async (language, said) => {
    await i18n.changeLanguage(language);
    expect(cases.map(([op, values]) => conditionWords('매장', op, values))).toEqual(said);
  });
});

describe('a period is said once', () => {
  const period = { start: '2026-08-01', end: '2026-08-31' };
  const on = (op: string, ...values: string[]) => ({
    table: 'shop.orders',
    column: 'paid_at',
    op,
    values,
  });
  test.each([
    [[on('between', '2026-08-01', '2026-08-31')]],
    [[on('between', '2026-08-01 00:00:00', '2026-08-31 23:59:59.999')]],
    [[on('>=', '2026-08-01 00:00:00'), on('<', '2026-09-01 00:00:00')]],
    [[on('>=', '2026-08-01'), on('<=', '2026-08-31')]],
  ])('%j says no more than the period', (conditions) => {
    expect(besidePeriod(conditions, period)).toEqual([]);
    expect(periodOf([...conditions, on('<>', '취소')])).toEqual(period);
  });
  test('the day of a one-day period', () => {
    const day = { start: '2026-08-31', end: '2026-08-31' };
    expect(besidePeriod([on('=', '2026-08-31')], day)).toEqual([]);
  });
  test.each([
    // Half of it, another span, another column's other half, and anything without a period.
    [[on('>=', '2026-08-01')], period],
    [[on('between', '2026-07-31', '2026-08-31')], period],
    [[on('>=', '2026-08-01'), { ...on('<', '2026-09-01'), column: 'closed_at' }], period],
    [[on('is not null'), on('<>', '취소')], period],
    [[on('between', '2026-08-01', '2026-08-31')], null],
  ])('%j is still said', (conditions, given) => {
    expect(besidePeriod(conditions, given)).toEqual(conditions);
  });
  test.each([
    // Half of one, one of two columns, two at once, and numbers that are no days.
    [[on('>=', '2026-08-01')]],
    [[on('>=', '2026-08-01'), { ...on('<', '2026-09-01'), column: 'closed_at' }]],
    [
      [
        on('between', '2026-07-01', '2026-07-31'),
        { ...on('between', '2026-08-01', '2026-08-31'), column: 'closed_at' },
      ],
    ],
    [[on('>=', '50'), on('<', '60')]],
    [[on('>=', '202608'), on('<=', '202609')]],
    [[on('=', '2026-08-31')]],
  ])('%j keeps to no days of its own', (conditions) => {
    expect(periodOf(conditions)).toBeNull();
  });
});
