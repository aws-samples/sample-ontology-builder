import { expect, test } from 'vitest';
import i18n from '../i18n';
import { reasonText } from './definition-reasons';

test("a comparison's reason is said in the reader's language, its names and figures kept", async () => {
  await i18n.loadLanguages(['en', 'ja']);
  const said = "문서에만 있는 조건: status = 'paid' / 지표에만 있는 조건: amount > 0";
  expect(reasonText(said, 'ko')).toBe(said);
  expect(reasonText(said, 'en')).toBe(
    "Conditions only in the document: status = 'paid' / Conditions only in the metric: amount > 0",
  );
  expect(
    reasonText(
      '같은 조건의 다른 컬럼: 문서 db.p.amount, 지표 db.p.net (측정하지 못함): 측정 실패',
      'ja',
    ),
  ).toBe(
    '同じ条件の別の列: 文書 db.p.amount、指標 db.p.net (測定できませんでした): 測定に失敗しました',
  );
  expect(reasonText('데이터로 측정해 다릅니다: 문서 1,200.00, 지표 900.00', 'en')).toBe(
    'Measured on the data, different: document 1,200.00, metric 900.00',
  );
  expect(reasonText('비교 보류: 정의를 구조로 읽지 못함', 'en')).toBe(
    'Comparison pending: the definition could not be read as a structure',
  );
  expect(
    reasonText(
      '문서는 조건을 더합니다: shop.sales의 행 (최근 90일, paid_at); shop.returns의 행 없음',
      'en',
    ),
  ).toBe(
    'The document adds conditions: matching rows in shop.sales (last 90 days, paid_at); no matching rows in shop.returns',
  );
  expect(reasonText('', 'en')).toBe('');
});
