import { afterEach, expect, test } from 'vitest';
import i18n from '../i18n';
import ko from '../i18n/locales/ko/refusals';
import en from '../i18n/locales/en/refusals';
import ja from '../i18n/locales/ja/refusals';
import { sayRefusal, type QueryRefusal } from './refusals';

afterEach(async () => {
  await i18n.changeLanguage('ko');
});

test('refusal catalogues keep the same codes and interpolation parameters', () => {
  const fields = (text: string) =>
    [...new Set([...text.matchAll(/\{\{(\w+)\}\}/g)].map((match) => match[1]))].sort();
  const codes = Object.keys(ko).sort();
  for (const catalogue of [en, ja]) {
    expect(Object.keys(catalogue).sort()).toEqual(codes);
    for (const code of codes) {
      const key = code as keyof typeof ko;
      expect(fields(catalogue[key]), code).toEqual(fields(ko[key]));
      expect(catalogue[key], code).not.toMatch(/(?<!\{)\{\w+(?:![ars])?(?::[^{}]+)?\}(?!\})/);
    }
  }
});

test('known refusal codes preserve identifiers and use only their required parameters', async () => {
  const refusal = {
    code: 'column.unknown',
    params: { table: 'dw.orders', column: '주문번호', lng: 'ko' },
  };
  await i18n.changeLanguage('en');
  expect(sayRefusal(i18n.getFixedT(null, 'refusals'), refusal)).toBe(
    'Column 주문번호 does not exist in dw.orders.',
  );
  await i18n.changeLanguage('ja');
  expect(sayRefusal(i18n.getFixedT(null, 'refusals'), refusal)).toBe(
    'dw.ordersに列주문번호はありません。',
  );
});

test('date clarification messages ask for dates without exposing model fields', async () => {
  const source = 'source_date';
  const refusals = [
    { code: 'period.column_elsewhere', params: { column_label: source } },
    {
      code: 'period.column_unused',
      params: { measure: 'revenue', own: source, column_label: 'other_date' },
    },
    { code: 'period.quote_not_asked', params: { quote: source } },
    { code: 'period.quote_without_year', params: { quote: source } },
    { code: 'time.ambiguous', params: { table_label: 'orders', candidates: source } },
    {
      code: 'window.anchor_self',
      params: {
        text: `revenue: 창의 기준일(anchor)이 세는 행의 날짜 자신(${source})이라 행마다 늘 창 안이거나 늘 밖입니다. 특정 날짜의 앞뒤 며칠이면 창 대신 그 측정값의 조건(filters)에 날짜 범위를 between으로 적으세요(예: 3월 10일 전 3일은 between [3월 7일, 3월 9일]). 대상마다의 가장 이른·늦은 날 기준이면 anchor_pick을 적으세요.`,
      },
    },
  ];
  for (const language of ['ko', 'en', 'ja']) {
    await i18n.changeLanguage(language);
    for (const refusal of refusals) {
      const text = sayRefusal(i18n.getFixedT(null, 'refusals'), refusal);
      expect(text, refusal.code).toContain(source);
      expect(text, refusal.code).not.toMatch(
        /period\.column|RelativePeriod|anchor_pick|filters|rows_in|between/,
      );
    }
  }
});

test('unknown, missing and non-scalar refusal parameters keep the original fallback', async () => {
  await i18n.changeLanguage('en');
  const t = i18n.getFixedT(null, 'refusals');
  expect(sayRefusal(t, undefined)).toBeUndefined();
  expect(sayRefusal(t, { code: 'future.refusal', params: {} })).toBeUndefined();
  expect(sayRefusal(t, { code: 'column.unknown' })).toBeUndefined();
  for (const column of [undefined, null, {}, [], false, Infinity]) {
    expect(
      sayRefusal(t, { code: 'column.unknown', params: { table: 'dw.orders', column } }),
    ).toBeUndefined();
  }
});

test('finite compiler words are localized only in their declared parameter slots', async () => {
  const cases: {
    code: string;
    parameter: string;
    params: Record<string, string>;
    words: [string, string, string][];
  }[] = [
    {
      code: 'date.form_unknown',
      parameter: 'use',
      params: { column: '원본이름' },
      words: [
        ['기간', 'period', '期間'],
        ['파티션', 'partition', 'パーティション'],
        ['기준일', 'reference day', '基準日'],
        ['시간 단위', 'time grain', '時間粒度'],
      ],
    },
    ...['derive.not_additive', 'derive.snapshot_days'].map((code) => ({
      code,
      parameter: 'what',
      params: { measure: '원본이름', of: '원본이름', table_label: '원본이름', hint: '' },
      words: [
        ['비중', 'share', '割合'],
        ['누적', 'running total', '累計'],
        ['합', 'sum', '合計'],
      ] as [string, string, string][],
    })),
    {
      code: 'spec.over_dimension',
      parameter: 'kind',
      params: { what: '원본이름', table: '원본이름', column: '원본이름', hint: '' },
      words: [['기준', 'dimension', '集計軸']],
    },
    {
      code: 'spec.over_measure',
      parameter: 'kind',
      params: { what: '원본이름', table: '원본이름', column: '원본이름', hint: '' },
      words: [
        ['측정값', 'measure', '測定値'],
        ['조건', 'condition', '条件'],
      ],
    },
    ...['needs', 'extra'].map((parameter) => ({
      code: 'period.relative_fields',
      parameter,
      params: { relative: 'last_days', needs: 'n', extra: 'month' },
      words: [['없음', 'none', 'なし']] as [string, string, string][],
    })),
  ];
  for (const [language, position] of [
    ['en', 1],
    ['ja', 2],
  ] as const) {
    await i18n.changeLanguage(language);
    const t = i18n.getFixedT(null, 'refusals');
    for (const item of cases)
      for (const words of item.words) {
        const text = sayRefusal(t, {
          code: item.code,
          params: { ...item.params, [item.parameter]: words[0] },
        });
        expect(text, `${item.code}.${item.parameter}`).toContain(words[position]);
        expect(text?.replaceAll('원본이름', ''), item.code).not.toMatch(/[가-힣]/);
      }
  }
});

test('nested compiler hints translate their wrappers while preserving Korean source names', async () => {
  const source = '원본이름';
  const snapshotHints = [
    ' 지금까지의 대상 수는 대상마다 첫 날을 구한 뒤(over) 그 날로 세세요.',
    ' 하루로 묻거나, 날짜를 일 단위 기준으로 넣어 그날 안에서 구하세요.',
    ` 대신 (1) 기간의 마지막 날(2026-10-31) 하루로 물어 그날의 ${source}별 비중을 구하거나, (2) ${source}을(를) 일 단위 기준으로도 넣어 날마다 그날 안의 비중(within)을 구하세요.`,
    ` 대신 (1) 기간 없이 최신일 하루로 물어 그날의 ${source}별 비중을 구하거나, (2) ${source}을(를) 일 단위 기준으로도 넣어 날마다 그날 안의 비중(within)을 구하세요.`,
  ];
  const subjectHint =
    ' 두 테이블의 같은 값은 각자의 행 번호일 수 있어 같은 대상으로 보지 않았습니다 (unverified). 같은 대상이면 지식에서 확인해 주세요.';
  const tablesHint = ` 이을 수 있는 테이블: dw.${source}(id).`;
  const cases: QueryRefusal[] = [
    { code: 'answer.unanswerable', params: { reason: '답할 수 없는 질문입니다.' } },
    {
      code: 'rows_in.not_yet',
      params: {
        table_label: source,
        newest: '2026-10-31',
        hint: ' 그 다음 기간은 아직 없습니다. 끝난 기간으로 물어 주세요.',
      },
    },
    {
      code: 'measure.incomplete',
      params: { measure: source, hint: ` column ${source}이(가) 있는 테이블: dw.${source}.` },
    },
    ...['spec.over_dimension', 'spec.over_measure'].map((code) => ({
      code,
      params: {
        what: source,
        kind: code === 'spec.over_dimension' ? '기준' : '측정값',
        table: source,
        column: source,
        hint: ` ${source}은(는) 안쪽 d0입니다: table "over", column "d0".`,
      },
    })),
    ...snapshotHints.map((hint) => ({
      code: 'derive.snapshot_days',
      params: { measure: source, table_label: source, of: source, what: '누적', hint },
    })),
    ...[subjectHint, tablesHint, subjectHint + tablesHint].map((hint) => ({
      code: 'rows_in.subject',
      params: { table: source, candidates: 'db.a, db.b', hint },
    })),
    {
      code: 'window.empty',
      params: {
        text: `${source}: 창의 시작(start_days=1)은 끝(end_days=0)보다 앞이어야 합니다. 끝은 포함하지 않으니, 기준일 전 7일은 -7과 0입니다.`,
      },
    },
    {
      code: 'window.anchor_self',
      params: {
        text: `${source}: 창의 기준일(anchor)이 세는 행의 날짜 자신(${source})이라 행마다 늘 창 안이거나 늘 밖입니다. 특정 날짜의 앞뒤 며칠이면 창 대신 그 측정값의 조건(filters)에 날짜 범위를 between으로 적으세요(예: 3월 10일 전 3일은 between [3월 7일, 3월 9일]). 대상마다의 가장 이른·늦은 날 기준이면 anchor_pick을 적으세요.`,
      },
    },
    ...[
      '질문의 기간이 고른 하루와 이 기준일이 서로 맞지 않습니다.',
      '한 수치에만 붙은 기준일은 다른 수치의 기준일과 섞입니다.',
      '기준일 조건이 여럿입니다.',
      '하루(=) 또는 이어진 날들(between)이 아닙니다.',
    ].map((why) => ({
      code: 'period.key_condition',
      params: {
        said: `${source}은(는) 날짜로 나뉜 파티션의 기준일입니다: ${why} 기준일은 조건이 아니라 period(start·end, column은 그 기준일)로 적으세요.`,
      },
    })),
    {
      code: 'period.key_condition',
      params: {
        said: `${source}은(는) 문자로 저장된 시각 컬럼입니다: 이 컬럼의 시각은 UTC가 아닌 시차로 저장되어 시각끼리 견줄 수 없습니다. 하루 단위 period로 적으세요. 날짜는 조건이 아니라 period(start·end, column은 이 컬럼)로 적으세요.`,
      },
    },
  ];
  for (const language of ['en', 'ja']) {
    await i18n.changeLanguage(language);
    const t = i18n.getFixedT(null, 'refusals');
    for (const item of cases) {
      const text = sayRefusal(t, item);
      expect(text, item.code).toBeTruthy();
      if (JSON.stringify(item.params).includes(source)) expect(text, item.code).toContain(source);
      expect(text?.replaceAll(source, ''), item.code).not.toMatch(/[가-힣]/);
    }
  }
});

test('source labels, unrecognized hints and unrelated what or kind values are not rewritten', async () => {
  for (const language of ['en', 'ja']) {
    await i18n.changeLanguage(language);
    const t = i18n.getFixedT(null, 'refusals');
    expect(
      sayRefusal(t, { code: 'date.form_unknown', params: { column: '기간', use: '파티션' } }),
    ).toContain('기간');
    expect(
      sayRefusal(t, { code: 'across.unreachable', params: { table_label: '원본', what: '비중' } }),
    ).toContain('비중');
    expect(
      sayRefusal(t, {
        code: 'compare.unlike',
        params: { measure: '원본', kind: '기준', other: '누적' },
      }),
    ).toContain('기준');
    const hint = ' 원문 진단: 확인할 수 없는 사유입니다.';
    expect(
      sayRefusal(t, { code: 'measure.incomplete', params: { measure: '원본', hint } }),
    ).toContain(hint);
    const reason = '문서 인용: 답할 수 없는 질문입니다.';
    expect(sayRefusal(t, { code: 'answer.unanswerable', params: { reason } })).toBe(reason);
  }
});
