import i18n from '../i18n';
import { metricProblem } from './problems';

const code = 'verify.unverified: TOO_MANY_REQUESTS: Rate exceeded';

test('a metric the engine turned away is said so in the reader language, with its reason', async () => {
  expect(metricProblem(code)).toBe(
    '일시 오류(엔진 부하)로 확인하지 못함: TOO_MANY_REQUESTS: Rate exceeded',
  );
  await i18n.changeLanguage('en');
  expect(metricProblem(code)).toBe(
    'Not verified: the engine turned the check away (TOO_MANY_REQUESTS: Rate exceeded)',
  );
  await i18n.changeLanguage('ja');
  expect(metricProblem(code)).toBe(
    'エンジンの負荷による一時的なエラーで未確認: TOO_MANY_REQUESTS: Rate exceeded',
  );
  await i18n.changeLanguage('ko');
});

test('a problem in the check own words is said as it is', () => {
  expect(metricProblem('SQL 계획 실패: COLUMN_NOT_FOUND')).toBe('SQL 계획 실패: COLUMN_NOT_FOUND');
});
