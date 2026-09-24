import { recentChanges } from './KnowledgePanel';
import type { ChangeSet, KnowledgeVersion } from '../../lib/knowledge';

const version = (
  n: number,
  origin: string,
  counts: [number, number, number],
): KnowledgeVersion => ({
  version: n,
  created_at: `2026-09-24T0${n}:00:00Z`,
  origin,
  applied: 'automatic',
  tables: counts[0],
  joins: counts[1],
  metrics: counts[2],
  valid_metrics: counts[2],
  graph_loaded: true,
});

test('the latest versions say what made them and what they changed, newest first', () => {
  const versions = [
    version(1, 'analysis-a', [17, 41, 80]),
    version(2, 'conversation:c1', [17, 41, 80]),
    version(3, 'change:x', [17, 41, 80]),
    version(4, 'analysis-b', [17, 46, 93]),
  ];
  const changes = [{ id: 'x', title: '매출 이름 정리', applied_version: 3 } as ChangeSet];
  expect(recentChanges(versions, changes).map((c) => [c.version, c.what, c.detail])).toEqual([
    [4, '재분석', '지표 +13 · 조인 +5'],
    [3, '편집', '매출 이름 정리'],
    [2, '대화', '용어를 배움'],
  ]);
});
