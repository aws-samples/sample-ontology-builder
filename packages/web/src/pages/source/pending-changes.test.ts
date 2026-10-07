import type { ChangeSet } from '../../lib/knowledge';
import { cameFrom, chosenOf, toggled } from './pending-changes';

const set = (id: string) => ({ id }) as ChangeSet;

test('a change set says where it came from', () => {
  expect(cameFrom('conversation:c1')).toBe('pending.fromConversation');
  expect(cameFrom('document:d1')).toBe('pending.fromDocument');
  expect(cameFrom('')).toBe('pending.proposal');
  expect(cameFrom(undefined)).toBe('pending.proposal');
});

test('everything waiting is chosen but what was left out, new arrivals too', () => {
  const left = toggled(new Set(), 'b');
  expect(chosenOf([set('a'), set('b'), set('c')], left)).toEqual(['a', 'c']);
  expect(chosenOf([set('a'), set('b'), set('c')], toggled(left, 'b'))).toEqual(['a', 'b', 'c']);
});
