import { expect, test } from 'vitest';
import { jobError } from './jobs';

test('a coded error is said in the reader language, an unknown code by its own words', () => {
  expect(jobError('job.deadline_passed')).toBe(
    '제한 시간 안에 끝나지 않아 중단된 것으로 봅니다. 다시 시도해 주세요.',
  );
  // A table outside a member's scope is not said to be missing: it is out of reach.
  expect(jobError('[source.out_of_scope] Table shop.orders does not exist')).toBe(
    '읽을 수 있는 범위 밖의 테이블입니다.',
  );
  expect(jobError('[scope.policy_too_large] 2048자를 넘는 정책')).toMatch(/너무 잘게/);
  expect(jobError('[scope.something_new] 새 거절의 말')).toBe('새 거절의 말');
  // Words that only begin with brackets are the job's own.
  expect(jobError('[주의] 원래 메시지')).toBe('[주의] 원래 메시지');
  expect(jobError('Athena timed out')).toBe('Athena timed out');
  expect(jobError('')).toBe('');
});
