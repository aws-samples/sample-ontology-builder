import { tableTitle, type TableKnowledge } from './knowledge';

const titled = (label: string) => tableTitle({ name: 'raw_name', label } as TableKnowledge);

test('a label that runs into a description is cut to its name', () => {
  expect(titled('game_02 공통캐릭터마스터 - 캐릭터 생성일, 레벨 등')).toBe('game_02 공통캐릭터마스터');
  expect(titled('공통환불내역 테이블로, 결제 취소를 담는다')).toBe('공통환불내역');
  expect(titled('매출 트랜잭션')).toBe('매출 트랜잭션');
  expect(titled('')).toBe('raw_name');
});
