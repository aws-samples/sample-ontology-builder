import { afterEach, expect, test } from 'vitest';
import i18n from '../i18n';
import { decisionDisplay, type Decision } from './decision-display';
import { initialKnowledge, type KnowledgeSnapshot } from './knowledge';

const base = {
  id: 'case-1',
  members: [] as string[],
  kind: 'registry',
  impact: 'unknown' as const,
  basis: 'b',
  state: 'open' as const,
  state_revision: 1,
  assignee: '',
};
const snapshot = {
  ...initialKnowledge('p'),
  metrics: [
    {
      id: 'db.sales.revenue',
      name: 'revenue',
      label: '매출',
      i18n: {
        en: {
          label: 'Revenue',
          description: '',
          synonyms: [],
          origin: 'generated',
          basis: '',
          needs_review: false,
        },
      },
    },
  ],
} as unknown as KnowledgeSnapshot;

afterEach(async () => {
  await i18n.changeLanguage('ko');
});

test("a registry decision code says is shown in the reader's language", async () => {
  const change: Decision = {
    ...base,
    title: '매출: 계산 기준을 바꿀까요?',
    reason: '사용 중인 지표의 계산 정의가 새 분석 결과와 다릅니다.',
    said: { code: 'metric_change', params: { metric: 'db.sales.revenue', name: '매출' } },
  };
  const spread: Decision = {
    ...base,
    title: "기본 필터 '우리 회사'을(를) 아직 걸지 않은 표 2개에도 걸까요?",
    reason: '…',
    said: {
      code: 'default_filter_spread',
      params: { term: '우리 회사', count: 2, columns: 'uploads.customer_id' },
    },
  };
  // In Korean, the words the server wrote.
  expect(decisionDisplay(change, snapshot).title).toBe(change.title);
  expect(decisionDisplay(change, snapshot).reason).toBe(change.reason);
  expect(decisionDisplay(spread, snapshot).title).toBe(spread.title);
  await i18n.changeLanguage('en');
  expect(decisionDisplay(change, snapshot).title).toBe('Revenue: change how it is calculated?');
  expect(decisionDisplay(spread, snapshot).title).toBe(
    "Apply the default filter '우리 회사' to 2 more tables too?",
  );
  expect(decisionDisplay(spread, snapshot).reason).toMatch(/: uploads\.customer_id$/);
  // One without them (registered before) keeps its words.
  const before = { ...change, said: undefined };
  expect(decisionDisplay(before, snapshot).title).toBe(change.title);
});
